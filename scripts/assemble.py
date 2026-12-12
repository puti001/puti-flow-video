"""Google Flow 成片組裝腳本（支援 9:16 直式 1088x1904 與 16:9 橫式 1920x1080，純 ffmpeg）。"""
import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ASPECT_PRESETS = {
    "9:16": {
        "width": 1088,
        "height": 1904,
        "phone_width": 720,
        "phone_height": 1280,
        "fontsize": 48,
        "y_offset": 140,
        "wrap_cols": 14,
        "thumb_w": 270,
    },
    "16:9": {
        "width": 1920,
        "height": 1080,
        "phone_width": 1280,
        "phone_height": 720,
        "fontsize": 52,
        "y_offset": 80,
        "wrap_cols": 26,
        "thumb_w": 320,
    },
}


def _run(cmd: list[str], cwd: Path | None = None) -> None:
    res = subprocess.run(
        cmd, capture_output=True, text=True, check=False,
        cwd=str(cwd) if cwd else None,
    )
    if res.returncode != 0:
        raise RuntimeError(f"指令失敗 ({res.returncode}): {' '.join(cmd)}\n{res.stderr}")


def _probe_duration(media_path: Path) -> float:
    res = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(media_path)],
        capture_output=True, text=True, check=False,
    )
    return float(res.stdout.strip() or 0.0)


def _has_audio(media_path: Path) -> bool:
    res = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index", "-of", "csv=p=0", str(media_path)],
        capture_output=True, text=True, check=False,
    )
    return bool(res.stdout.strip())


def _resolve_font(user_font: str | None) -> Path | None:
    candidates: list[Path] = []
    if user_font:
        candidates.append(Path(user_font).expanduser())
    for base in (Path.cwd(), Path(__file__).resolve().parent.parent):
        candidates.append(base / "fonts" / "GenSekiGothic2TW-B.otf")
        candidates.append(base / "fonts" / "NotoSansTC-Bold.otf")
    if os.name == "nt":
        candidates.extend([
            Path(r"C:\Windows\Fonts\msjhbd.ttc"),
            Path(r"C:\Windows\Fonts\msjh.ttc"),
            Path(r"C:\Windows\Fonts\kaiu.ttf"),
        ])
    elif sys.platform == "darwin":
        candidates.extend([
            Path("/System/Library/Fonts/PingFang.ttc"),
            Path("/System/Library/Fonts/STHeiti Medium.ttc"),
            Path("/Library/Fonts/Arial Unicode.ttf"),
        ])
    else:
        candidates.extend([
            Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"),
            Path("/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc"),
        ])
    for p in candidates:
        if p.is_file():
            return p.resolve()
    return None


def _wrap_subtitle(text: str, max_cols: int) -> str:
    """依螢幕寬度對過長字幕做簡單斷行（不切斷英文單字）。"""
    text = text.strip()
    if len(text) <= max_cols or "\n" in text:
        return text
    mid = len(text) // 2
    for offset in range(0, min(5, mid)):
        for pos in (mid + offset, mid - offset):
            if 0 < pos < len(text) and text[pos - 1] in "，。！？、；： ":
                return text[:pos].strip() + "\n" + text[pos:].strip()
    return text[:max_cols] + "\n" + text[max_cols:]


def _build_still_card(img_path: Path, dur: float, preset: dict, tmp_dir: Path, name: str) -> Path:
    if not img_path.is_file():
        raise FileNotFoundError(f"找不到圖片檔: {img_path}")
    w, h = preset["width"], preset["height"]
    out_seg = tmp_dir / f"{name}.mp4"
    vf = (
        f"scale={w}:{h}:force_original_aspect_ratio=decrease,"
        f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:black,"
        "fps=24,format=yuv420p"
    )
    _run([
        "ffmpeg", "-y",
        "-loop", "1", "-t", f"{dur:.3f}", "-i", str(img_path),
        "-f", "lavfi", "-t", f"{dur:.3f}", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000",
        "-vf", vf, "-map", "0:v:0", "-map", "1:a:0",
        "-c:v", "libx264", "-crf", "17", "-preset", "medium",
        "-c:a", "aac", "-b:a", "192k", "-shortest", str(out_seg),
    ], cwd=tmp_dir)
    return out_seg


_WIN_RESERVED = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
    *(f"COM{s}" for s in ("\u00b9", "\u00b2", "\u00b3")),
    *(f"LPT{s}" for s in ("\u00b9", "\u00b2", "\u00b3")),
}


def _validate_safe_id(name: str, label: str = "識別碼") -> str:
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
        raise ValueError(f"不安全的 {label}（禁止路徑字元、空白結尾或系統保留名稱）: {name!r}")
    return cleaned


def _build_shot(shot: dict, work_dir: Path, tmp_dir: Path, idx: int, font_name: str | None, preset: dict) -> Path:
    sid = _validate_safe_id(str(shot["shot_id"]), "shot_id")
    dialogue = str(shot.get("dialogue") or "").strip()
    raw_mp4 = work_dir / sid / "flow_raw.mp4"
    if not raw_mp4.is_file():
        raise FileNotFoundError(f"{sid}: 找不到 {raw_mp4}")

    v_dur = _probe_duration(raw_mp4)
    has_bg_audio = _has_audio(raw_mp4)
    w, h = preset["width"], preset["height"]

    vf_parts = [
        f"scale={w}:{h}:force_original_aspect_ratio=decrease",
        f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:black",
        "fps=24",
        "format=yuv420p",
    ]
    if dialogue and font_name:
        wrapped = _wrap_subtitle(dialogue, preset["wrap_cols"])
        sub_txt = tmp_dir / f"seg_{idx:03d}_sub.txt"
        sub_txt.write_text(wrapped, encoding="utf-8")
        vf_parts.append(
            f"drawtext=fontfile='{font_name}':"
            f"textfile='{sub_txt.name}':expansion=none:"
            f"fontsize={preset['fontsize']}:fontcolor=white:borderw=4:bordercolor=black@0.85:"
            "box=1:boxcolor=black@0.45:boxborderw=14:line_spacing=8:"
            f"x=(w-text_w)/2:y=h-th-{preset['y_offset']}"
        )
    vf_chain = ",".join(vf_parts)

    out_seg = tmp_dir / f"seg_{idx:03d}.mp4"
    if has_bg_audio:
        _run([
            "ffmpeg", "-y", "-i", str(raw_mp4),
            "-vf", vf_chain,
            "-af", "aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,loudnorm=I=-16:TP=-1.5:LRA=11",
            "-c:v", "libx264", "-crf", "17", "-preset", "medium",
            "-c:a", "aac", "-ar", "48000", "-b:a", "192k", str(out_seg),
        ], cwd=tmp_dir)
    else:
        _run([
            "ffmpeg", "-y", "-i", str(raw_mp4),
            "-f", "lavfi", "-t", f"{v_dur:.3f}", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000",
            "-vf", vf_chain, "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "libx264", "-crf", "17", "-preset", "medium",
            "-c:a", "aac", "-ar", "48000", "-b:a", "192k", "-shortest", str(out_seg),
        ], cwd=tmp_dir)
    return out_seg


def _normalize_final_loudness(src_mp4: Path, dst_mp4: Path) -> None:
    probe_res = subprocess.run(
        ["ffmpeg", "-y", "-i", str(src_mp4), "-af", "loudnorm=I=-16:TP=-1.5:LRA=11:print_format=json", "-f", "null", os.devnull],
        capture_output=True, text=True, check=False,
    )
    m = re.search(r"\{\s*\"input_i\"\s*:.*?\}", probe_res.stderr, re.S)
    if not m:
        shutil.copy2(src_mp4, dst_mp4)
        return
    stats = json.loads(m.group(0))
    try:
        in_i = float(stats["input_i"])
    except (KeyError, ValueError, TypeError):
        shutil.copy2(src_mp4, dst_mp4)
        return
    if not math.isfinite(in_i) or in_i <= -69.0:
        shutil.copy2(src_mp4, dst_mp4)
        return

    af = (
        f"loudnorm=I=-16:TP=-1.5:LRA=11:"
        f"measured_I={stats['input_i']}:measured_TP={stats['input_tp']}:"
        f"measured_LRA={stats['input_lra']}:measured_thresh={stats['input_thresh']}:"
        f"offset={stats['target_offset']}:linear=true"
    )
    _run([
        "ffmpeg", "-y", "-i", str(src_mp4),
        "-c:v", "copy", "-af", af,
        "-c:a", "aac", "-ar", "48000", "-b:a", "192k", str(dst_mp4),
    ])


def main() -> int:
    parser = argparse.ArgumentParser(description="Google Flow 純 ffmpeg 成片組裝工具")
    parser.add_argument("shots_json", type=Path, help="分鏡設定 JSON")
    parser.add_argument("--work-dir", type=Path, required=True, help="包含各鏡 flow_raw.mp4 的資料夾")
    parser.add_argument("--out-dir", type=Path, required=True, help="輸出成片資料夾")
    parser.add_argument("--aspect", choices=["9:16", "16:9"], help="覆寫影片比例（預設讀 shots.json）")
    parser.add_argument("--font", help="指定中文字型路徑")
    parser.add_argument("--cover", type=Path, help="可選：片頭封面圖路徑（定格 0.8 秒）")
    parser.add_argument("--back", type=Path, help="可選：片尾封底圖路徑（定格 1.2 秒）")
    args = parser.parse_args()

    spec = json.loads(args.shots_json.read_text(encoding="utf-8"))
    shots = spec["shots"]
    seen_ids: set[str] = set()
    for idx, s in enumerate(shots, 1):
        raw_sid = s.get("shot_id")
        if raw_sid is None or not str(raw_sid).strip():
            raise ValueError(f"第 {idx} 鏡缺少 shot_id")
        sid = _validate_safe_id(str(raw_sid), "shot_id")
        if sid.casefold() in seen_ids:
            raise ValueError(f"shots.json 存在重複或大小寫衝突的 shot_id: {sid}")
        seen_ids.add(sid.casefold())
    title = _validate_safe_id(str(spec.get("project", "video")), "project")
    aspect = args.aspect or spec.get("aspect", "9:16")
    if aspect not in ASPECT_PRESETS:
        raise ValueError(f"不支援的 aspect: {aspect}（僅支援 9:16 / 16:9）")
    preset = ASPECT_PRESETS[aspect]

    out_dir = args.out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    font_path = _resolve_font(args.font)
    print(f"[spec] {title} | {aspect} ({preset['width']}x{preset['height']})")
    print(f"[font] {font_path or '找不到字型（將不燒錄字幕）'}")

    with tempfile.TemporaryDirectory(prefix="assemble_flow_") as tmp_str:
        tmp = Path(tmp_str)
        font_name = None
        if font_path:
            local_font = tmp / f"sub_font{font_path.suffix}"
            shutil.copy2(font_path, local_font)
            font_name = local_font.name

        segs: list[Path] = []
        if args.cover:
            segs.append(_build_still_card(args.cover.resolve(), 0.8, preset, tmp, "000_cover"))
        segs.extend(_build_shot(s, args.work_dir.resolve(), tmp, idx, font_name, preset) for idx, s in enumerate(shots, 1))
        if args.back:
            segs.append(_build_still_card(args.back.resolve(), 1.2, preset, tmp, "999_back"))

        concat_txt = tmp / "concat.txt"
        concat_txt.write_text("\n".join(f"file '{s.name}'" for s in segs), encoding="utf-8")

        raw_concat = tmp / "raw_concat.mp4"
        out_1080 = out_dir / f"{title}_1080p.mp4"
        out_phone = out_dir / f"{title}_phone.mp4"
        out_grid = out_dir / "review_1fps.jpg"

        _run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_txt), "-c", "copy", str(raw_concat)])
        _normalize_final_loudness(raw_concat, out_1080)
        _run([
            "ffmpeg", "-y", "-i", str(out_1080),
            "-vf", f"scale={preset['phone_width']}:{preset['phone_height']}",
            "-c:v", "libx264", "-crf", "23", "-preset", "medium",
            "-c:a", "aac", "-b:a", "128k", str(out_phone),
        ])
        total_dur = max(1, math.ceil(_probe_duration(out_1080)))
        rows = max(1, math.ceil(total_dur / 6))
        _run([
            "ffmpeg", "-y", "-i", str(out_1080),
            "-vf", f"fps=1,scale={preset['thumb_w']}:-1,tile=6x{rows}",
            "-frames:v", "1", str(out_grid),
        ])

    print(f"[ok] 成片:     {out_1080} ({out_1080.stat().st_size} bytes)")
    print(f"[ok] 手機版:   {out_phone} ({out_phone.stat().st_size} bytes)")
    print(f"[ok] 1fps 審查: {out_grid}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
