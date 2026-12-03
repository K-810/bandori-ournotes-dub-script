#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""yomi.py —— 读音核对：把稿子过一遍 TTS 前端，打出「表記→读音」，并报可疑项。

为什么需要它：日语里有一批**同形异读**的词（例如 `弾ける` 会念成 はじける，应为 ひける）。
前端（Open JTalk / pyopenjtalk）按词典选读音，读错了也听得懂，所以不扫一遍发现不了。
清单见 references/11-同形异读.md——**那张表列不全，这个脚本才是发现手段。**

用法（必须用装了 pyopenjtalk 的解释器，通常就是 GPT-SoVITS 的内嵌 runtime）：

    <runtime>\\python.exe tools/yomi.py 稿子.txt            # 逐行打出含汉字的读音
    <runtime>\\python.exe tools/yomi.py 稿子.txt --check     # 只报可疑项（有则退出码 1）
    <runtime>\\python.exe tools/yomi.py 稿子.txt --check --quiet   # 只给汇总

只读稿子，不改任何文件；不含任何剧情原文。
"""

import argparse
import os
import re
import sys

try:
    import pyopenjtalk
except ImportError:
    sys.stderr.write(
        "读不到 pyopenjtalk。请用带它的解释器运行，例如：\n"
        '  & "D:\\GPT-SoVITS-v2pro-20250604\\runtime\\python.exe" tools\\yomi.py 稿子.txt\n'
    )
    sys.exit(2)

HERE = os.path.dirname(os.path.abspath(__file__))
TABLE = os.path.join(HERE, "..", "references", "11-同形异读.md")
KANJI = re.compile(r"[\u4e00-\u9fff]")


def load_table():
    """从 references/11-同形异读.md 读「表記 → (正确读, 是否硬判)」。
    只取第二节（实测会读错）的表；第三节那张是「别乱注」的反向表，不作为判据。
    处理列写「上下文」的算软判（两种读法都可能对），其余算硬判。"""
    pairs = {}
    if not os.path.exists(TABLE):
        return pairs
    in_risky = False
    with open(TABLE, encoding="utf-8") as f:
        for line in f:
            if line.startswith("## "):
                in_risky = "会读错" in line
                continue
            if not in_risky or not line.startswith("|"):
                continue
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if len(cells) < 2 or cells[0].startswith("---") or "表記" in cells[0]:
                continue
            form = cells[0].strip("` ")
            read = "".join(re.findall(r"[ぁ-んァ-ヴー]+", cells[1].replace(" ", "")))[:12]
            soft = len(cells) >= 5 and "上下文" in cells[-1]
            if form and read:
                pairs[form] = (read, not soft)
    return pairs


def kata2hira(s):
    return "".join(chr(ord(c) - 0x60) if "ァ" <= c <= "ヶ" else c for c in s)


def nodes_of(sentence):
    """返回 [(表記, 读音片假名, 起始字符偏移)]；失败时给空表。"""
    try:
        nodes = pyopenjtalk.run_frontend(sentence)
    except Exception:
        return []
    out, pos = [], 0
    for n in nodes:
        s = n.get("string") or ""
        out.append((s, n.get("read") or "", pos))
        pos += len(s)
    return out


def reading_of_span(nodes, start, length):
    """取 [start, start+length) 这段文字实际被念成什么（跨节点时拼接）。"""
    end, got = start + length, []
    for s, r, p in nodes:
        if p < end and p + len(s) > start:
            got.append(r)
    return "".join(got)


def main():
    ap = argparse.ArgumentParser(add_help=True)
    ap.add_argument("draft", help="台词稿（每行「说话人：日语」；说话人标记不参与读音）")
    ap.add_argument("--check", action="store_true", help="只报可疑项")
    ap.add_argument("--quiet", action="store_true", help="不逐条打印，只给汇总")
    args = ap.parse_args()

    if not os.path.exists(args.draft):
        sys.stderr.write("找不到 %s\n" % args.draft)
        return 2

    table = load_table()
    seen = {}          # 表記 → {读音: 首次出现的行}
    findings = []      # (行号, 类型, 说明)

    with open(args.draft, encoding="utf-8") as f:
        for no, raw in enumerate(f, 1):
            line = raw.rstrip("\n")
            if not line.strip() or line.lstrip().startswith(("#", "【", "[")):
                continue
            i = max(line.find("："), line.find(":"))
            body = line[i + 1:] if i >= 0 else line
            nodes = nodes_of(body)
            if not nodes:
                continue
            if not args.check and not args.quiet:
                dump = [(s, r) for s, r, _ in nodes if s and KANJI.search(s)]
                sys.stdout.write("%d\t%s\n" % (no, " | ".join("%s→%s" % n for n in dump)))
            for s, r, _ in nodes:
                if s and KANJI.search(s):
                    seen.setdefault(s, {}).setdefault(r, no)
            # 表内词条：按字符区间取读音（跨节点也能算，如 春日影 被切成 春日+影）
            for form, (want, hard) in table.items():
                at = body.find(form)
                if at < 0:
                    continue
                got = reading_of_span(nodes, at, len(form))
                if not got:
                    continue
                if kata2hira(got) == kata2hira(want):
                    findings.append((no, "风险词（读法正确）", "%s→%s" % (form, got)))
                elif hard:
                    findings.append((no, "读法与表不符", "%s→%s（应为 %s）" % (form, got, want)))
                else:
                    findings.append((no, "需人工判断", "%s→%s（表给的是 %s；视句意而定）" % (form, got, want)))
    for surface, reads in sorted(seen.items()):
        if len(reads) > 1:
            findings.append((min(reads.values()), "同稿两读",
                             "%s → %s" % (surface, " / ".join(sorted(reads)))))

    bad = [x for x in findings if x[1] not in ("风险词（读法正确）", "需人工判断")]
    if args.check or args.quiet:
        for no, kind, msg in findings:
            mark = "·" if kind in ("风险词（读法正确）", "需人工判断") else "!"
            sys.stdout.write("%s 第 %d 行  %s  %s\n" % (mark, no, kind, msg))
    sys.stdout.write(
        "\n表内词条 %d 条　逐行读音 %d 个　可疑 %d 项\n"
        % (len(table), len(seen), len(bad))
    )
    if bad:
        sys.stdout.write("可疑项逐条确认；表内词条的正确读法见 references/11-同形异读.md\n")
        return 1
    sys.stdout.write("未发现可疑项。表列不全，仍需按 11 第四节人工过一遍「改了意思也读得通」的地方。\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
