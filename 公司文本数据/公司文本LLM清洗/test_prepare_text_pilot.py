"""最小回归检查：python -m unittest discover -s 公司文本数据/公司文本LLM清洗。"""
import unittest

from prepare_text_pilot import make_blocks, noise_spans, packets, select_blocks


class CleaningTest(unittest.TestCase):
    def test_headers_and_numbers(self):
        header = "平安银行股份有限公司第三章管理层讨论与分析2024年年度报告"
        text = f"利润增长3.14%，不会下降。23{header}未来不计划裁员。24{header}工资-2.5%。"
        blocks, noise = make_blocks(text)
        clean = "".join(b["clean_text"] for b in blocks)
        self.assertEqual(len(noise), 2)
        self.assertIn("3.14%，不会下降。", clean)
        self.assertIn("未来不计划裁员。", clean)
        self.assertIn("工资-2.5%。", clean)
        self.assertNotIn(header, clean)
        self.assertEqual("".join(b["raw_text"] for b in blocks), text)

    def test_single_header_not_deleted(self):
        text = "23平安银行股份有限公司第三章管理层讨论与分析2024年年度报告"
        self.assertEqual(noise_spans(text), [])

    def test_decimal_not_a_title_and_crlf(self):
        text = "商誉75.68亿元。税率下降0.82个百分点。\r\n利润不会下降。186.21衍生品投资资金来源自有资金。"
        blocks, _ = make_blocks(text)
        self.assertEqual("".join(b["raw_text"] for b in blocks), text)
        self.assertTrue(all(b["section"] == "未识别章节" for b in blocks))
        self.assertEqual(blocks[0]["clean_text"], "商誉75.68亿元。")

    def test_header_adjacent_to_decimal_keeps_digits(self):
        header = "平安银行股份有限公司第三章管理层讨论与分析2024年年度报告"
        text = f"3.123{header}继续经营。24{header}结束。"
        blocks, _ = make_blocks(text)
        self.assertIn("3.123", "".join(b["clean_text"] for b in blocks))

    def test_noise_only_and_missing_topic(self):
        text = "\x00\n联系电话123456。"
        blocks, _ = make_blocks(text)
        select_blocks(blocks, short=False)
        self.assertTrue(all(not b["selected"] for b in blocks))
        self.assertTrue(all(not b["topics"] for b in blocks))

    def test_context_and_negative_outlook(self):
        text = "联系电话123456。公司成立于1990年。虽然今年订单很好。但是明年需求可能下滑。不代表长期趋势。"
        blocks, _ = make_blocks(text)
        select_blocks(blocks, short=False)
        selected = "".join(b["clean_text"] for b in blocks if b["selected"])
        self.assertIn("虽然今年订单很好。但是明年需求可能下滑。不代表长期趋势。", selected)
        self.assertFalse(blocks[0]["selected"])

    def test_positions_and_long_table(self):
        text = "项目20242023数量" * 400 + "。未来预计工资不下降。"
        blocks, _ = make_blocks(text)
        self.assertEqual("".join(b["raw_text"] for b in blocks), text)
        self.assertTrue(any(b["table_or_long_review"] for b in blocks))
        self.assertTrue(all(text[b["start"]:b["end"]] == b["raw_text"] for b in blocks))
        self.assertTrue(all(len(b["raw_text"]) <= 1200 for b in blocks))

    def test_duplicate_and_packets(self):
        text = ("未来员工薪酬计划保持稳定，" * 10 + "。") * 200
        blocks, _ = make_blocks(text)
        select_blocks(blocks, short=True)
        self.assertTrue(any(b["duplicate_of"] for b in blocks))
        combined = "".join(packets(blocks))
        self.assertTrue(all(b["block_id"] in combined for b in blocks))

    def test_short_text_kept_and_priority(self):
        text = "（一）经营计划2025年我们计划继续推进。品牌建设工作。客户服务工作。（二）其他事项公司获得奖项。"
        blocks, _ = make_blocks(text)
        select_blocks(blocks, short=True)
        self.assertTrue(all(b["selected"] for b in blocks if b["clean_text"]))
        self.assertTrue(any(b["priority_section"] for b in blocks))

    def test_priority_children_and_packet_overlap(self):
        text = "3.7未来展望2025年公司计划发展。3.7.1经营情况本行继续调整。品牌建设。3.8其他事项公司报告情况。"
        blocks, _ = make_blocks(text)
        self.assertTrue(next(b["priority_section"] for b in blocks if "品牌建设" in b["clean_text"]))
        self.assertFalse(blocks[-1]["priority_section"])
        # 跨包不能只有“参见上包”的悬空引用：每包首次出现的正文仍实际提供。
        many, _ = make_blocks(("工资保持稳定，" * 80 + "。") * 300)
        select_blocks(many, short=True)
        self.assertTrue(all("工资保持稳定，" in packet for packet in packets(many)))

    def test_outlook_variant_and_implicit_outlook(self):
        text = "十一、公司未来发展的展望2025年继续发展。品牌建设。十二、其他事项公司报告情况。"
        blocks, _ = make_blocks(text)
        select_blocks(blocks, short=False)
        self.assertTrue(next(b["selected"] for b in blocks if "品牌建设" in b["clean_text"]))
        implicit, _ = make_blocks("该方案有较好的市场前景。")
        select_blocks(implicit, short=False)
        self.assertTrue(implicit[0]["selected"])
        self.assertIn("Q10", implicit[0]["topics"])
        variant, _ = make_blocks("六、公司关于公司未来发展的讨论与分析(一)行业格局和趋势。品牌建设。")
        self.assertTrue(variant[-1]["priority_section"])


if __name__ == "__main__":
    unittest.main()
