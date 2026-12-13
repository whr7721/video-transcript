"""抖音热评抓取：复用 data/browser 登录态，拦截 comment/list 接口提取置顶评与高赞热评。

    python comments.py "https://v.douyin.com/xxxx/"
    python comments.py "https://www.douyin.com/video/7xxx" --top 20 --out data/jobs/<id>/comments.md
    python comments.py --job <job_id> --top 20

用途：补齐视频口播盲区——置顶评论常含博主真实链接/引流话术，高赞热评常直接点出收费墙、平台限制或打假信息。
"""
import argparse
import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import scrape  # noqa: E402


def _parse_comments(payloads, top=20):
    seen = set()
    items = []
    for entry in payloads:
        body = entry.get("body")
        if not isinstance(body, dict):
            continue
        for c in body.get("comments") or []:
            cid = str(c.get("cid") or "")
            if cid and cid in seen:
                continue
            if cid:
                seen.add(cid)
            user = c.get("user") or {}
            items.append({
                "cid": cid,
                "author": user.get("nickname") or "",
                "text": (c.get("text") or "").strip(),
                "likes": int(c.get("digg_count") or 0),
                "replies": int(c.get("reply_comment_total") or 0),
                "pinned": bool(c.get("stick_position")),
                "ip": c.get("ip_label") or "",
                "is_author": bool(c.get("label_text") == "作者"),
            })
    items.sort(key=lambda x: (not x["pinned"], -x["likes"]))
    return items[:top]


def render_markdown(url, comments, title=""):
    lines = ["# 抖音热评摘录", ""]
    if title:
        lines.append(f"- **作品**：{title}")
    lines.append(f"- **链接**：{url}")
    lines.append(f"- **抓取条数**：{len(comments)}")
    lines.append("")
    if not comments:
        lines.append("（未截获评论数据，可能为无评论、页面未触发评论加载或登录态受限）")
        return "\n".join(lines) + "\n"
    for i, c in enumerate(comments, 1):
        tags = []
        if c["pinned"]:
            tags.append("置顶")
        if c["is_author"]:
            tags.append("作者")
        if c["ip"]:
            tags.append(c["ip"])
        tag_str = f" [{' · '.join(tags)}]" if tags else ""
        lines.append(
            f"{i}. **{c['author']}**{tag_str}（👍 {c['likes']} · 💬 {c['replies']}）：{c['text']}"
        )
    return "\n".join(lines) + "\n"


async def _fetch_raw(url, wait=6.0, profile=None):
    from playwright.async_api import async_playwright

    prof = Path(profile) if profile else scrape.DEFAULT_PROFILE
    captured = []

    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            str(prof),
            headless=True,
            viewport={"width": 1280, "height": 900},
            args=["--disable-blink-features=AutomationControlled"],
        )
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()

        async def on_response(resp):
            if "aweme/v1/web/comment/list" not in resp.url:
                return
            try:
                body = await resp.json()
                captured.append({"url": resp.url, "status": resp.status, "body": body})
            except Exception:
                pass

        page.on("response", lambda r: asyncio.create_task(on_response(r)))
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=30000)
            await page.wait_for_timeout(int(wait * 1000))
            # 轻滚触发评论区 XHR（若页面尚未自动请求）
            if not captured:
                await page.mouse.wheel(0, 800)
                await page.wait_for_timeout(3000)
            final_url = page.url
            title = await page.title()
        finally:
            await ctx.close()

    return final_url, title, captured


def fetch_comments(url, *, top=20, wait=6.0, profile=None):
    final_url, title, captured = asyncio.run(_fetch_raw(url, wait=wait, profile=profile))
    comments = _parse_comments(captured, top=top)
    return {"url": final_url, "title": title, "comments": comments, "raw_batches": len(captured)}


def main(argv=None):
    parser = argparse.ArgumentParser(description="抓取抖音置顶评论与高赞热评")
    parser.add_argument("url", nargs="?", help="抖音视频链接或短链")
    parser.add_argument("--job", help="已有拾文 job_id，自动读取链接并写入该 job 目录")
    parser.add_argument("--top", type=int, default=20, help="保留前 N 条热评（默认 20）")
    parser.add_argument("--wait", type=float, default=6.0, help="页面等待秒数（默认 6）")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    parser.add_argument("--out", help="写入指定 Markdown 文件路径")
    args = parser.parse_args(argv)

    target_url = args.url
    job_dir = None
    title = ""
    if args.job:
        import store
        job_dir = Path(store.DATA) / "jobs" / args.job
        meta = json.loads((job_dir / "transcript.json").read_text(encoding="utf-8"))
        target_url = target_url or meta.get("sourceUrl") or meta.get("url")
        title = meta.get("title") or ""
    if not target_url:
        raise SystemExit("请提供抖音链接或 --job <job_id>")

    data = fetch_comments(target_url, top=args.top, wait=args.wait)
    if title:
        data["title"] = title
    md = render_markdown(data["url"], data["comments"], title=data.get("title") or "")

    if job_dir:
        (job_dir / "comments.json").write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        (job_dir / "comments.md").write_text(md, encoding="utf-8")
    if args.out:
        Path(args.out).write_text(md, encoding="utf-8")

    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        print(md)


if __name__ == "__main__":
    main()
