# -*- coding: utf-8 -*-
"""把 Cookie 注入 Chromium，打开 WeLearn 平台页面并截图（验证平台端真实显示）。

用法：python tools/shot_platform.py
产物：docs/platform_course.png（课程页）、docs/platform_study.png（学习页/单元列表）
"""
import sys
import time

from playwright.sync_api import sync_playwright

CID = "294"
CLASSID = "790931"
COOKIE_FILE = "tools/cookie.txt"


def parse_cookie(raw):
    out = []
    for part in raw.split(";"):
        if "=" not in part:
            continue
        name, value = part.split("=", 1)
        name, value = name.strip(), value.strip()
        if not name:
            continue
        out.append({
            "name": name,
            "value": value,
            "domain": ".sflep.com",
            "path": "/",
            "secure": True,
            "httpOnly": False,
            "sameSite": "Lax",
        })
    return out


def main():
    raw = open(COOKIE_FILE, encoding="utf-8").read().strip()
    cookies = parse_cookie(raw)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context(viewport={"width": 1440, "height": 900},
                                  locale="zh-CN",
                                  user_agent=("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                                              "AppleWebKit/537.36 (KHTML, like Gecko) "
                                              "Chrome/131.0.0.0 Safari/537.36"))
        ctx.add_cookies(cookies)
        page = ctx.new_page()

        page.goto("https://welearn.sflep.com/student/course_info.aspx",
                  wait_until="networkidle", timeout=60000)
        time.sleep(2)
        page.screenshot(path="docs/platform_course.png", full_page=True)
        print("course page:", page.title(), page.url)

        url = f"https://welearn.sflep.com/student/StudyCourse.aspx?cid={CID}&classid={CLASSID}"
        page.goto(url, wait_until="networkidle", timeout=60000)
        time.sleep(4)
        page.screenshot(path="docs/platform_study.png", full_page=True)
        print("study page:", page.title(), page.url)

        # 展开左侧目录（单元列表 + 完成状态）
        for sel in ("text=目录", "[title='目录']", ".catalog", "#catalogBtn"):
            try:
                page.click(sel, timeout=3000)
                print("clicked", sel)
                break
            except Exception:
                continue
        time.sleep(3)
        page.screenshot(path="docs/platform_units.png", full_page=False)

        # 展开 Unit 1，看逐条完成状态
        try:
            page.click("text=Unit 1 Free Therapy", timeout=5000)
            time.sleep(3)
            page.screenshot(path="docs/platform_unit1.png", full_page=False)
            print("unit1 expanded")
            page.click("text=Listening", timeout=5000)
            time.sleep(3)
            page.screenshot(path="docs/platform_items.png", full_page=False)
            print("listening expanded")
        except Exception as e:
            print("expand fail", e)

        # 课程列表页（显示整体百分比）
        page.goto("https://welearn.sflep.com/student/my_course.aspx",
                  wait_until="networkidle", timeout=60000)
        time.sleep(2)
        page.screenshot(path="docs/platform_course.png", full_page=True)

        text = page.inner_text("body")[:4000]
        marks = [w for w in ("已完成", "未完成", "进行中", "学习进度", "%") if w in text]
        print("markers:", marks)
        browser.close()


if __name__ == "__main__":
    sys.exit(main())
