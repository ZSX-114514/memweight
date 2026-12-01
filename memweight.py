"""memweight —— 给「不想被压缩掉的记忆」赋权重、加固、衰减，事后查漏。

为什么有这个工具
    长对话被自动压缩时，是把整段上下文换成一份摘要。写摘要的是机器，
    它不知道哪一句对你有用。它能保住事实，保不住「哪句是要害」。
    人能做的不是抢过开关，是事先给东西赋权重——用得多的加固、
    闲置的慢慢糊掉、要紧的标成「必须逐字」，压完再拿清单去核。

    一句话：它不阻止压缩，也不做「选段压缩」；它让你在压缩前后都有据可查。
"""
import argparse
import json
import os
import sys
from datetime import datetime

DEFAULT_DATA = "weights.json"
DEFAULT_PLAN = "out/plan.md"
DEFAULT_DIGEST = "out/digest.md"


def now():
    return datetime.now()


def load(path):
    if not os.path.exists(path):
        return {"updated": None, "entries": []}
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save(db, path):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    db["updated"] = now().isoformat(timespec="seconds")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(db, f, ensure_ascii=False, indent=2)


def idle_days(e):
    """这条多久没动过。"""
    last = e.get("last_used") or e.get("updated") or now().isoformat()
    try:
        t = datetime.fromisoformat(last)
    except ValueError:
        return 0
    return max(0, (now() - t).days)


def effective(e):
    """有效权重 = 基础 + 用过加成 - 闲置衰减。

    - 用过：每 3 次加 1 分，最多加 2 分。
    - 闲置：每 7 天减 1 分。
    - 落在 0..6。
    """
    base = e.get("weight", 3)
    bonus = min(2, e.get("hits", 0) // 3)
    decay = idle_days(e) // 7
    return max(0, min(6, base + bonus - decay))


def next_id(db):
    n = len(db["entries"]) + 1
    while any(x["id"] == "w%04d" % n for x in db["entries"]):
        n += 1
    return "w%04d" % n


def cmd_add(a, db):
    anchors = [x.strip() for x in (a.anchor or "").split(",") if x.strip()]
    for e in db["entries"]:
        if e["text"] == a.text:               # 同文不重复记，只更新
            e.update({"weight": max(0, min(5, a.weight)), "survive": a.survive,
                      "anchors": anchors, "why": a.why or "",
                      "updated": now().isoformat(timespec="seconds")})
            save(db, a.data)
            print("更新 %s（同文已在表里）" % e["id"])
            return
    e = {"id": next_id(db), "text": a.text, "weight": max(0, min(5, a.weight)),
         "survive": a.survive, "anchors": anchors, "why": a.why or "", "hits": 0,
         "updated": now().isoformat(timespec="seconds"),
         "last_used": now().isoformat(timespec="seconds")}
    db["entries"].append(e)
    save(db, a.data)
    print("加上 %s 权重 %d 存活 %s" % (e["id"], e["weight"], e["survive"]))


def cmd_touch(a, db):
    for e in db["entries"]:
        if e["id"] == a.id:
            e["hits"] = e.get("hits", 0) + 1
            e["last_used"] = now().isoformat(timespec="seconds")
            save(db, a.data)
            print("%s 用过 %d 次，有效权重 %d" % (e["id"], e["hits"], effective(e)))
            return
    print("没有这个 id。表里是：" + "、".join(x["id"] for x in db["entries"]))


def cmd_list(a, db):
    es = sorted(db["entries"], key=lambda e: (-effective(e), e["id"]))
    if not es:
        print("表是空的。先用 add 往里放。")
        return
    print("%-6s %-4s %-4s %-4s %-9s %s" % ("id", "基础", "用过", "有效", "存活", "内容"))
    print("-" * 84)
    for e in es:
        print("%-6s %-4d %-4d %-4d %-9s %s" % (
            e["id"], e["weight"], e.get("hits", 0), effective(e), e["survive"], e["text"][:44]))
    print("-" * 84)
    print("共 %d 条；有效≥5 逐字档 %d 条；0 分（已糊）%d 条" % (
        len(es), sum(1 for e in es if effective(e) >= 5), sum(1 for e in es if effective(e) == 0)))


def cmd_decay(a, db):
    print("闲置衰减预报（不动它就往下掉；touch 一次能止住）")
    print("-" * 84)
    dropped = 0
    for e in sorted(db["entries"], key=lambda x: idle_days(x), reverse=True):
        eff = effective(e)
        if eff != e["weight"]:
            dropped += 1
        print("%s%-6s 闲置 %2d 天  基础 %d → 有效 %d   %s" % (
            "↓ " if eff != e["weight"] else "  ", e["id"], idle_days(e),
            e["weight"], eff, e["text"][:38]))
    print("-" * 84)
    print("已经掉下来的 %d 条。掉到 0 的会只剩编号。" % dropped)


def cmd_distill(a, db):
    es = sorted(db["entries"], key=lambda e: (-effective(e), e["id"]))
    out = a.out or DEFAULT_DIGEST
    tiers = {"verbatim": [], "gist": [], "hint": [], "faded": []}
    for e in es:
        eff = effective(e)
        if eff >= 5:
            tiers["verbatim"].append(e)
        elif eff >= 3:
            tiers["gist"].append(e)
        elif eff >= 1:
            tiers["hint"].append(e)
        else:
            tiers["faded"].append(e)
    lines = ["# 我的摘要（%s）" % now().strftime("%Y-%m-%d %H:%M"), "",
             "> 分档规则：有效 ≥5 逐字；3-4 只留要点；1-2 只剩线索；0 标「已模糊」。",
             "> 有效权重 = 基础 + 用过加成 - 闲置衰减。用得多就难糊，放着就糊。", ""]
    if tiers["verbatim"]:
        lines += ["## 逐字留下", ""]
        for e in tiers["verbatim"]:
            lines.append("- %s（%s）" % (e["text"], e["id"]))
            if e.get("why"):
                lines.append("  - 凭什么：" + e["why"])
        lines.append("")
    if tiers["gist"]:
        lines += ["## 只留要点", ""]
        for e in tiers["gist"]:
            head = e["text"].split("：")[0].split("。")[0]
            lines.append("- " + (head if len(head) >= 8 else e["text"][:40]))
        lines.append("")
    if tiers["hint"]:
        lines += ["## 只剩线索", ""]
        for e in tiers["hint"]:
            lines.append("- %s……（原文在 %s）" % (e["text"][:16], e["id"]))
        lines.append("")
    if tiers["faded"]:
        lines += ["## 已模糊", "",
                  "只剩编号：" + "、".join(e["id"] for e in tiers["faded"]), ""]
    os.makedirs(os.path.dirname(os.path.abspath(out)) or ".", exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    print("摘要写到 %s" % out)
    print("逐字 %d ／ 要点 %d ／ 线索 %d ／ 已模糊 %d" % (
        len(tiers["verbatim"]), len(tiers["gist"]), len(tiers["hint"]), len(tiers["faded"])))


def cmd_plan(a, db):
    keep = [e for e in db["entries"] if e["survive"] != "optional" and effective(e) >= 3]
    keep.sort(key=lambda e: (-effective(e), e["id"]))
    low = [e for e in db["entries"] if e not in keep]
    out = a.out or DEFAULT_PLAN
    lines = ["# 压缩前承重清单（%s）" % now().strftime("%Y-%m-%d %H:%M"), "",
             "> 压缩把上下文换成摘要之前，先把「不许丢」的写在这里。", ""]
    for e in keep:
        tag = {"verbatim": "必须逐字", "digest": "可概括、关键词要留"}.get(e["survive"], e["survive"])
        lines += ["## %s｜有效 %d（基础 %d，用过 %d）｜%s" % (
            e["id"], effective(e), e["weight"], e.get("hits", 0), tag), "",
            "- 事情：" + e["text"]]
        if e["anchors"]:
            lines.append("- 锚点：" + "、".join(e["anchors"]) + "（摘要里这些词全空，就算丢了）")
        if e.get("why"):
            lines.append("- 凭什么留：" + e["why"])
        lines.append("")
    if low:
        lines += ["---", "", "允许被压掉的：" + "；".join(e["text"][:20] for e in low), ""]
    os.makedirs(os.path.dirname(os.path.abspath(out)) or ".", exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    print("清单写到 %s，承重 %d 条，允许丢 %d 条" % (out, len(keep), len(low)))


def split_blocks(text):
    """按空行切段。共现核对以「段」为单位，不用整篇，也不用单行：
    篇太松（别处的同一个词也算中），行太紧（摘要一换行就散）。"""
    blocks, cur = [], []
    for ln in text.splitlines():
        if ln.strip() == "":
            if cur:
                blocks.append("\n".join(cur))
                cur = []
        else:
            cur.append(ln)
    if cur:
        blocks.append("\n".join(cur))
    return blocks


def cmd_audit(a, db):
    """核摘要：锚点必须**在同一段里共现**才算数。

    这条规则来自邻近检索的老做法（Oracle 的 NEAR、OpenSearch 的 span_near）：
    两个词分别出现在文档里，不等于它们说的是同一件事。
    所以：
      全部锚点在同一段     → 在位
      只命中一部分         → 分散（报这一处缺哪个）
      一个锚点都没有       → 丢了
      条目只有一个锚点     → 弱（词在不能证明事在，补第二个锚点）
    """
    if not os.path.exists(a.summary):
        print("读不到摘要文件：" + a.summary)
        sys.exit(2)
    with open(a.summary, "r", encoding="utf-8", errors="replace") as f:
        text = f.read()
    blocks = split_blocks(text)
    check = [e for e in db["entries"] if e["survive"] != "optional" and effective(e) >= 3]
    if not check:
        print("没有需要核的条目。")
        return
    missing, partial, weak = [], [], []
    print("核 %d 条（对着 %s，共 %d 段）" % (len(check), os.path.basename(a.summary), len(blocks)))
    print("-" * 84)
    for e in sorted(check, key=lambda x: -effective(x)):
        anchors = e["anchors"]
        if not anchors:
            print("  ? %-6s 无锚点，核不了（补 anchor）" % e["id"])
            continue
        hits = []
        for i, b in enumerate(blocks):
            got = [t for t in anchors if t in b]
            if got:
                hits.append((i, got))
        if not hits:
            missing.append(e)
            print("  - %-6s 丢了  锚点全缺：%s  ｜ %s"
                  % (e["id"], "、".join(anchors), e["text"][:30]))
            continue
        best_i, best_got = max(hits, key=lambda x: len(x[1]))
        line = next((ln.strip() for ln in blocks[best_i].splitlines()
                     if best_got[0] in ln), "")
        if len(anchors) == 1:
            weak.append(e)
            print("  ~ %-6s 弱    只有一个锚点「%s」，词在不能证明事在  ｜ %s"
                  % (e["id"], anchors[0], e["text"][:26]))
        elif len(best_got) == len(anchors):
            print("  + %-6s 在位  %s" % (e["id"], e["text"][:40]))
        else:
            partial.append(e)
            gap = [t for t in anchors if t not in best_got]
            print("  ! %-6s 分散  锚点没在同一段里共现，这一处缺：%s  ｜ %s"
                  % (e["id"], "、".join(gap), e["text"][:24]))
        if line:
            print("        摘要里：%s" % line[:76])
    print("-" * 84)
    bad = len(missing) + len(partial) + len(weak)
    if bad:
        print("结论：%d 条没核住（丢了 %d、分散 %d、单锚点 %d）。"
              % (bad, len(missing), len(partial), len(weak)))
        if weak:
            print("单锚点不算丢，但也不算核过——给它补第二个锚点。")
        sys.exit(1)
    print("结论：承重的都在，而且都在同一段里共现。")


def main():
    p = argparse.ArgumentParser(description="记忆权重表：赋权重、加固、衰减、出摘要、查漏")
    p.add_argument("--data", default=DEFAULT_DATA, help="权重表路径，默认 ./weights.json")
    sub = p.add_subparsers(dest="cmd", required=True)

    pa = sub.add_parser("add", help="加一条并赋权重")
    pa.add_argument("--text", required=True)
    pa.add_argument("--weight", type=int, default=3, help="0-5")
    pa.add_argument("--survive", default="digest", choices=["verbatim", "digest", "optional"])
    pa.add_argument("--why", default="")
    pa.add_argument("--anchor", default="", help="逗号分隔，摘要里必须出现的词")

    pt = sub.add_parser("touch", help="记一次「这条帮到我了」")
    pt.add_argument("--id", required=True)

    sub.add_parser("list", help="看全表（按有效权重排）")
    sub.add_parser("decay", help="看闲置衰减预报")

    ps = sub.add_parser("distill", help="按有效权重写摘要")
    ps.add_argument("--out", default="")

    pp = sub.add_parser("plan", help="生成压缩前承重清单")
    pp.add_argument("--out", default="")

    pu = sub.add_parser("audit", help="拿清单核摘要，抓丢了什么")
    pu.add_argument("--summary", required=True)

    a = p.parse_args()
    db = load(a.data)
    {"add": cmd_add, "touch": cmd_touch, "list": cmd_list, "decay": cmd_decay,
     "distill": cmd_distill, "plan": cmd_plan, "audit": cmd_audit}[a.cmd](a, db)


if __name__ == "__main__":
    main()
