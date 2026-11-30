"""核验一次试点的追溯关系，并另建审阅摘录目录；不调用模型、不覆盖结果。

用法：python verify_pilot.py 结果目录
默认核验最新一次已完成清洗的结果（不会选择 --sample-only 结果）。
"""
import argparse
from collections import Counter
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re

from prepare_text_pilot import HERE, TOPICS, clean_span, write_json


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def check(condition, message):
    if not condition:
        raise ValueError(message)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("result", nargs="?", type=Path)
    args = parser.parse_args()
    result = args.result
    if result is None:
        result = max(p.parent for p in (HERE / "结果").glob("*/run_manifest.json")
                     if not read_json(p)["sample_only"])
    manifest = read_json(result / "run_manifest.json")
    folders = sorted((result / "documents").iterdir())
    check(len(folders) == manifest["sample_size"] == 50, "试点应有50篇")
    count = Counter()
    per_question = Counter()
    backup_review, evidence_review, noise_review = [], [], []
    for folder in folders:
        data = read_json(folder / "blocks.json")
        # read_text 默认把 CRLF 转成 LF，会破坏原始字符位置和哈希。
        text = (folder / "original.txt").read_bytes().decode("utf-8")
        blocks = data["blocks"]
        check(hashlib.sha256(text.encode()).hexdigest() == data["metadata"]["text_sha256"], f"{folder.name}: 原文哈希变化")
        check("".join(b["raw_text"] for b in blocks) == text, f"{folder.name}: 未完整覆盖原文")
        cursor = 0
        ids = {b["block_id"]: b for b in blocks}
        noise = [(n["start"], n["end"], n["reason"]) for n in data["removed_noise"]]
        noise_positions = {i for start, end, _ in noise for i in range(start, end)}
        for n in data["removed_noise"]:
            check(text[n["start"]:n["end"]] == n["raw_text"], "噪声追溯失败")
            noise_review.append(f"{folder.name} {n['start']}:{n['end']} {n['reason']}\n{n['raw_text']!r}\n")
        question_index = read_json(folder / "question_index.json")
        for kind, selected in (("candidate", True), ("backup", False)):
            packet_text = "\n".join(p.read_text(encoding="utf-8") for p in sorted(folder.glob(f"{kind}_*.txt")))
            for b in blocks:
                if b["selected"] == selected and b["clean_text"]:
                    check(f"[{b['block_id']} |" in packet_text, f"{folder.name}: 包缺少{b['block_id']}")
        for block in blocks:
            start, end = block["start"], block["end"]
            check(start == cursor and text[start:end] == block["raw_text"], f"{folder.name}: 位置错误")
            check(block["clean_text"] == clean_span(text, start, end, noise), f"{folder.name}: 清洗不可复现")
            # 除明确页眉/控制符之外，数字、符号和否定均不得凭空消失。
            expected = "".join(c for i, c in enumerate(text[start:end], start)
                               if i not in noise_positions and not c.isspace())
            check(re.sub(r"\s", "", block["clean_text"]) == expected, f"{folder.name}: 非噪声字符丢失")
            cursor = end
            if block["duplicate_of"]:
                check(ids[block["duplicate_of"]]["clean_text"] == block["clean_text"], "误去重")
            if block["clean_text"] and not block["selected"]:
                backup_review.append(f"{folder.name} {block['block_id']} {block['selection_reason']}\n"
                                     f"章节：{block['section']}\n{block['clean_text']}\n")
            count["blocks"] += 1
            count["selected_blocks"] += int(block["selected"])
            count["backup_blocks"] += int(bool(block["clean_text"]) and not block["selected"])
        check(cursor == len(text), "原文末尾遗漏")
        for question in TOPICS:
            hits = question_index[question]["block_ids"]
            check(hits == [b["block_id"] for b in blocks if question in b["topics"]], "问题索引不一致")
            check(all(ids[i]["selected"] for i in hits), "关键词命中块被放入备用")
            per_question[question] += bool(hits)
        # 审阅索引：每份报告的工资、人数、资本成本及正反展望各取首个候选，包含上下文。
        chosen = set()
        for condition in (
            lambda b: "Q08" in b["topics"],
            lambda b: "Q09" in b["topics"],
            lambda b: "Q14" in b["topics"],
            lambda b: b["forward_hint"] and b["risk_hint"],
            lambda b: b["priority_section"],
        ):
            candidates = [i for i, b in enumerate(blocks) if condition(b)]
            if candidates:
                i = candidates[0]
                chosen.update(j for j in (i-1, i, i+1) if 0 <= j < len(blocks))
        evidence_review.append(f"\n===== {folder.name} =====\n")
        for i in sorted(chosen):
            b = blocks[i]
            evidence_review.append(f"[{b['block_id']}] {b['section']}\n{b['clean_text']}\n")
    review = result / ("核验_" + datetime.now().strftime("%Y%m%d_%H%M%S_%f"))
    review.mkdir()
    (review / "备用块逐条审阅.txt").write_text("\n".join(backup_review), encoding="utf-8")
    (review / "证据上下文抽查.txt").write_text("\n".join(evidence_review), encoding="utf-8")
    (review / "删除噪声逐条审阅.txt").write_text("\n".join(noise_review), encoding="utf-8")
    metrics = manifest["results"]
    summary = dict(
        document_count=len(folders), integrity_checks="passed",
        **count, original_chars=sum(m["original_chars"] for m in metrics),
        cleaned_chars=sum(m["cleaned_chars"] for m in metrics),
        candidate_chars=sum(m["candidate_chars"] for m in metrics),
        documents_with_topic_hits=dict(per_question),
        semantic_recall="尚未通过LLM全文对照评价；程序核验不是语义正确率",
    )
    write_json(review / "verification.json", summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"核验目录：{review}")


if __name__ == "__main__":
    main()
