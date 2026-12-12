"""Google Flow 純雲端製片輔助工具（跨平台可攜版）：
1. stage        將本地首幀或參考圖複製到系統暫存目錄（符合 chrome-devtools-mcp 路徑限制）
2. clean        清理暫存上傳目錄
3. collect      從系統 Downloads 歸檔剛下載的 MP4 並以 ffprobe 驗證（含視訊與音訊串流資訊）
4. check-lines  檢查分鏡台詞字數是否符合 (N - 1) * 3 中文自然語速上限
"""
import argparse
import errno
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

STAGE_DIR = Path(tempfile.gettempdir()) / "flow_upload"
_WIN_RESERVED = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
    *(f"COM{s}" for s in ("\u00b9", "\u00b2", "\u00b3")),
    *(f"LPT{s}" for s in ("\u00b9", "\u00b2", "\u00b3")),
}


def _run(cmd: list[str], capture: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=capture, text=True, check=False)


def _validate_safe_filename(name: str, label: str = "檔名") -> str:
    """確保字串只代表單一安全檔名（擋路徑穿越、非法符號、尾端空白/句點及 Windows 保留名稱）。"""
    raw = name or ""
    cleaned = raw.strip()
    stem = cleaned.split(".")[0].upper() if cleaned else ""
    if (
        not cleaned
        or raw != cleaned
        or cleaned.endswith(".")
        or cleaned in (".", "..")
        or any(sep in cleaned for sep in ("/", "\\", "\x00"))
        or re.search(r'[<>:"|?*\x00-\x1f]', cleaned)
        or Path(cleaned).name != cleaned
        or stem in _WIN_RESERVED
    ):
        raise SystemExit(f"[error] 不安全的{label}（禁止路徑、尾端句點/空白、特殊字元或系統保留名稱）: {name!r}")
    return cleaned


def cmd_stage(args: argparse.Namespace) -> int:
    src = Path(args.image).expanduser().resolve()
    if not src.is_file():
        print(f"[error] 找不到圖片: {src}", file=sys.stderr)
        return 1
    STAGE_DIR.mkdir(parents=True, exist_ok=True)
    name = _validate_safe_filename(args.name or src.name, "--name")
    dst = (STAGE_DIR / name).resolve()
    if dst.parent != STAGE_DIR.resolve():
        print(f"[error] 目標路徑超出暫存目錄: {dst}", file=sys.stderr)
        return 1
    shutil.copy2(src, dst)
    print(str(dst))
    return 0


def cmd_clean(_: argparse.Namespace) -> int:
    if STAGE_DIR.exists():
        shutil.rmtree(STAGE_DIR, ignore_errors=True)
        print(f"[ok] 已清理暫存目錄: {STAGE_DIR}")
    else:
        print(f"[ok] 無須清理（目錄不存在）: {STAGE_DIR}")
    return 0


def probe_video(mp4_path: Path) -> dict:
    cmd = [
        "ffprobe", "-v", "error",
        "-show_entries", "format=duration,size:stream=codec_type,codec_name,width,height,r_frame_rate",
        "-of", "json", str(mp4_path),
    ]
    res = _run(cmd, capture=True)
    if res.returncode != 0:
        raise RuntimeError(f"ffprobe 失敗: {res.stderr.strip()}")
    return json.loads(res.stdout)


def _has_incomplete_sidecar(mp4_path: Path) -> bool:
    return any(
        Path(str(mp4_path) + ext).exists() or mp4_path.with_suffix(ext).exists()
        for ext in (".crdownload", ".part", ".tmp")
    )


def _atomic_move_file(src: Path, dst: Path, force: bool) -> None:
    """搬移檔案至 dst；預設採檔案系統層級原子防覆寫，加 --force 才經同目錄暫存檔原子替換。"""
    dst.parent.mkdir(parents=True, exist_ok=True)
    if force:
        fd, tmp_name = tempfile.mkstemp(prefix=".collect_", suffix=".tmp", dir=str(dst.parent))
        os.close(fd)
        tmp_path = Path(tmp_name)
        try:
            shutil.copy2(src, tmp_path)
            os.replace(tmp_path, dst)
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise
        src.unlink()
        return

    try:
        os.link(src, dst)
    except FileExistsError:
        raise
    except OSError as exc:
        if exc.errno not in (errno.EXDEV, errno.EPERM, errno.ENOTSUP, errno.EACCES):
            raise
        flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0)
        fd = os.open(dst, flags, 0o644)
        try:
            with os.fdopen(fd, "wb") as out_f, src.open("rb") as in_f:
                shutil.copyfileobj(in_f, out_f, length=1024 * 1024)
            shutil.copystat(src, dst)
        except Exception:
            dst.unlink(missing_ok=True)
            raise
        src.unlink()
        return

    src.unlink()


def cmd_collect(args: argparse.Namespace) -> int:
    raw_out = (args.out or "").strip()
    if not raw_out or raw_out.endswith(("/", "\\")):
        print(f"[error] --out 必須是具體檔案路徑，不可為目錄路徑: {args.out!r}", file=sys.stderr)
        return 1

    out_path = Path(raw_out).expanduser().resolve()
    if out_path.exists() and out_path.is_dir():
        print(f"[error] --out 不可指向已存在的目錄: {out_path}", file=sys.stderr)
        return 1
    _validate_safe_filename(out_path.name, "--out 檔名")

    target = Path(args.file).expanduser().resolve()
    if not target.is_file():
        print(f"[error] 指定的來源檔案不存在: {target}", file=sys.stderr)
        return 1
    if out_path.exists() and target.samefile(out_path):
        print(f"[error] 來源與目的為同一檔案（拒絕搬移）: {target}", file=sys.stderr)
        return 1
        print(f"[error] 指定的來源檔案不存在: {target}", file=sys.stderr)
        return 1
    if _has_incomplete_sidecar(target):
        print(f"[error] 偵測到下載中暫存檔，請稍候再試: {target}", file=sys.stderr)
        return 1

    size = target.stat().st_size
    if size < 50_000:
        print(f"[error] 檔案過小（{size} bytes），疑似未下載完整: {target}", file=sys.stderr)
        return 1

    info = probe_video(target)
    v_streams = [s for s in info.get("streams", []) if s.get("codec_type") == "video"]
    a_streams = [s for s in info.get("streams", []) if s.get("codec_type") == "audio"]
    dur = float(info.get("format", {}).get("duration", 0))
    if not v_streams or dur <= 0:
        print(f"[error] 來源檔案不含有效視訊串流（未搬移）: {target}", file=sys.stderr)
        return 1

    try:
        _atomic_move_file(target, out_path, force=args.force)
    except FileExistsError:
        print(f"[error] 輸出檔已存在，原子拒絕覆寫（請改名或加上 --force）: {out_path}", file=sys.stderr)
        return 1

    v = v_streams[0]
    print(
        f"[ok] {out_path} | {size} bytes | {v.get('width')}x{v.get('height')} "
        f"@ {v.get('r_frame_rate')} | {dur:.2f}s | audio_streams={len(a_streams)}"
    )
    return 0


def _count_spoken_chars(line: str) -> int:
    cleaned = re.sub(r"[\s，。！？、；：「」『』（）().,!?…—\-]", "", line)
    return len(cleaned)


def cmd_check_lines(args: argparse.Namespace) -> int:
    src = Path(args.input).expanduser().resolve()
    if not src.is_file():
        print(f"[error] 找不到檔案: {src}", file=sys.stderr)
        return 1

    entries: list[tuple[str, str, int]] = []
    if src.suffix.lower() == ".json":
        data = json.loads(src.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("shots"), list):
            raise SystemExit("[error] shots.json 格式錯誤：頂層必須為物件且包含 shots 陣列")
        default_sec = int(data.get("default_seconds", args.seconds))
        items = data["shots"]
        seen_ids: set[str] = set()
        for idx, item in enumerate(items, 1):
            raw_sid = item.get("shot_id")
            if raw_sid is None or not str(raw_sid).strip():
                raise SystemExit(f"[error] 第 {idx} 鏡缺少 shot_id")
            sid = _validate_safe_filename(str(raw_sid), "shot_id")
            if sid.casefold() in seen_ids:
                raise SystemExit(f"[error] shots.json 存在重複或大小寫衝突的 shot_id: {sid!r}")
            seen_ids.add(sid.casefold())
            line = item.get("dialogue") or item.get("line") or ""
            if isinstance(line, list):
                line = " ".join(str(x.get("line", "")) for x in line if isinstance(x, dict))
            sec = int(item.get("seconds") or item.get("duration") or default_sec)
            limit = args.max_chars if args.max_chars is not None else max(3, (sec - 1) * 3)
            entries.append((sid, str(line), limit))
    else:
        limit = args.max_chars if args.max_chars is not None else max(3, (args.seconds - 1) * 3)
        for idx, raw_line in enumerate(src.read_text(encoding="utf-8").splitlines(), 1):
            line = raw_line.strip()
            if line and not line.startswith("#"):
                entries.append((f"L{idx:02d}", line, limit))

    warn_count = 0
    for sid, line, limit in entries:
        n = _count_spoken_chars(line)
        flag = "WARN_OVER" if n > limit else "OK"
        if n > limit:
            warn_count += 1
        print(f"[{flag}] {sid}: {n}/{limit} 字 | {line}")

    print(f"[summary] 總計 {len(entries)} 鏡，超出字數上限: {warn_count} 鏡")
    return 1 if (args.strict and warn_count > 0) else 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Google Flow 純雲端製片輔助工具")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_stage = sub.add_parser("stage", help="複製圖片到系統暫存目錄供 chrome-devtools upload_file 使用")
    p_stage.add_argument("image", help="本地圖片路徑")
    p_stage.add_argument("--name", help="指定暫存檔名")
    p_stage.set_defaults(func=cmd_stage)

    p_clean = sub.add_parser("clean", help="清理系統暫存上傳目錄")
    p_clean.set_defaults(func=cmd_clean)

    p_collect = sub.add_parser("collect", help="先驗證再以原子方式將指定的 MP4 搬移至專案目標檔（預設不覆寫）")
    p_collect.add_argument("--file", required=True, help="下載好的來源 MP4 檔案路徑（必填）")
    p_collect.add_argument("--out", required=True, help="輸出 MP4 檔案路徑（不可為目錄）")
    p_collect.add_argument("--force", action="store_true", help="若 --out 已存在則允許替換覆寫")
    p_collect.set_defaults(func=cmd_collect)

    p_check = sub.add_parser("check-lines", help="檢查台詞字數是否超出 (N - 1) * 3 上限")
    p_check.add_argument("input", help="分鏡 JSON 或逐行台詞檔")
    p_check.add_argument("--seconds", type=int, default=5, help="預設每鏡秒數（預設 5 秒 -> 上限 12 字）")
    p_check.add_argument("--max-chars", type=int, default=None, help="手動覆寫最高中文字數上限")
    p_check.add_argument("--strict", action="store_true", help="有超長句時回傳非零退出碼")
    p_check.set_defaults(func=cmd_check_lines)

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
