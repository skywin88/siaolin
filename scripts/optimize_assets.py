import sys
from pathlib import Path
from PIL import Image

ROOT_DIR = Path(__file__).resolve().parent.parent


def optimize_image(src_path, dst_path, max_width=1920, quality=82, method=6):
    src = Path(src_path)
    dst = Path(dst_path)
    print(f"--- Processing: {src} -> {dst} ---")
    if not src.exists():
        raise FileNotFoundError(f"Source file not found: {src}")

    src_size = src.stat().st_size
    if src_size <= 0:
        raise ValueError(f"Source file is empty (0 bytes): {src}")

    with Image.open(src) as img:
        orig_w, orig_h = img.size
        print(
            f"Original: {orig_w}x{orig_h}, format={img.format}, mode={img.mode}, "
            f"file_size={src_size:,} bytes ({src_size/1024:.2f} KB)"
        )

        # Handle color mode
        if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
            img_converted = img.convert("RGBA")
        elif img.mode != "RGB":
            img_converted = img.convert("RGB")
        else:
            img_converted = img

        # Resize maintaining aspect ratio if width > max_width
        if orig_w > max_width:
            new_w = max_width
            new_h = int(round(orig_h * (max_width / orig_w)))
            print(f"Resizing from {orig_w}x{orig_h} to {new_w}x{new_h} using LANCZOS...")
            img_resized = img_converted.resize((new_w, new_h), Image.Resampling.LANCZOS)
        else:
            print(f"No downscaling needed: width {orig_w} <= {max_width}")
            img_resized = img_converted

        dst.parent.mkdir(parents=True, exist_ok=True)

        # Save as WebP
        img_resized.save(dst, format="WEBP", quality=quality, method=method)
        final_w, final_h = img_resized.size

    dst_size = dst.stat().st_size
    reduction = (1 - (dst_size / src_size)) * 100
    print(f"Output: {final_w}x{final_h}, file_size={dst_size:,} bytes ({dst_size/1024:.2f} KB)")
    print(f"Reduction: {reduction:.2f}%\n")

    return {
        "src": str(src),
        "dst": str(dst),
        "orig_dim": f"{orig_w}x{orig_h}",
        "final_dim": f"{final_w}x{final_h}",
        "orig_size_bytes": src_size,
        "orig_size_kb": round(src_size / 1024, 2),
        "final_size_bytes": dst_size,
        "final_size_kb": round(dst_size / 1024, 2),
        "reduction_pct": round(reduction, 2),
    }


def verify_all():
    tasks = [
        {
            "id": "1",
            "name": "Auth Background",
            "src": ROOT_DIR / "client" / "public" / "images" / "auth-bg.jpg",
            "dst": ROOT_DIR / "client" / "public" / "branding" / "auth-bg.webp",
            "max_width": 1920,
            "max_kb": 250,
        },
        {
            "id": "2",
            "name": "Gateway Background",
            "src": ROOT_DIR / "client" / "public" / "branding" / "gateway-banner.jpg",
            "dst": ROOT_DIR / "client" / "public" / "branding" / "gateway-bg.webp",
            "max_width": 1920,
            "max_kb": 150,
        },
    ]

    print("=" * 60)
    print("OPTIMIZATION & COMPRESSION PIPELINE")
    print("=" * 60)

    results = []
    has_error = False
    for t in tasks:
        try:
            r = optimize_image(t["src"], t["dst"], max_width=t["max_width"], quality=82, method=6)
            r["max_kb_limit"] = t["max_kb"]
            r["passed"] = (r["final_size_kb"] < t["max_kb"]) and (
                int(r["final_dim"].split("x")[0]) <= t["max_width"]
            )
            if not r["passed"]:
                has_error = True
            results.append(r)
        except Exception as exc:
            print(f"[ERROR] Task {t['id']} ({t['name']}) failed: {exc}", file=sys.stderr)
            has_error = True

    print("=" * 60)
    print("FINAL AUDIT & VERIFICATION REPORT")
    print("=" * 60)
    for r in results:
        status_str = "PASSED" if r["passed"] else "FAILED"
        print(f"File: {r['dst']}")
        print(f"  - Source: {r['src']} ({r['orig_dim']}, {r['orig_size_kb']} KB)")
        print(f"  - Output: {r['dst']} ({r['final_dim']}, {r['final_size_kb']} KB)")
        print(f"  - Reduction: {r['reduction_pct']}%")
        print(f"  - Constraint: < {r['max_kb_limit']} KB (Actual: {r['final_size_kb']} KB) -> {status_str}")
        print()

    if has_error:
        sys.exit(1)


if __name__ == "__main__":
    verify_all()
