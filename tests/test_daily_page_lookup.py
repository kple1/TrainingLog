import os
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import call, patch


with patch.dict(os.environ, {
    "NOTION_TOKEN": "notion-test",
    "NOTION_PARENT_PAGE_ID": "journal",
    "GMAIL_ADDRESS": "sender@example.invalid",
    "GMAIL_APP_PASSWORD": "mail-test",
    "RECIPIENT_EMAIL": "recipient@example.invalid",
    "SENDER_DISPLAY_NAME": "훈련",
    "AWS_LAMBDA_FUNCTION_NAME": "traininglog-test",
}), patch("dotenv.load_dotenv"):
    import send_daily_report as report


TARGET_DATE = date(2026, 11, 30)
DAILY_TITLE = "2026. 11. 30.\n훈련일지 243일차"


def month_block(block_id, *title_parts, block_type="heading_2", has_children=True):
    return {
        "id": block_id,
        "type": block_type,
        "has_children": has_children,
        block_type: {"rich_text": [{"plain_text": part} for part in title_parts]},
    }


def daily_block(page_id, title=DAILY_TITLE):
    return {"id": page_id, "type": "child_page", "child_page": {"title": title}}


class DailyPageLookupTests(unittest.TestCase):
    def test_keeps_direct_daily_page_lookup(self):
        root = [month_block("november", "2026년 11월"), daily_block("direct")]
        with patch.object(report, "list_children", return_value=root) as children:
            self.assertEqual(report.find_daily_page("journal", TARGET_DATE), ("direct", "훈련일지 243일차"))
        children.assert_called_once_with("journal")

    def test_reads_only_matching_year_and_month(self):
        root = [
            daily_block("template", "YYYY. MM. DD.\n훈련일지 N일차"),
            month_block("last-year", "2025년 11월"),
            month_block("january", "2026년 1월"),
            month_block("empty-november", "2026년 11월", has_children=False),
            month_block("unrelated", "2026년 11월 참고"),
            month_block("november", "2026년 ", "11월"),
        ]
        in_november = [daily_block("older", "2026. 11. 28. 훈련일지 242일차"), daily_block("today")]
        with patch.object(report, "list_children", side_effect=[root, in_november]) as children:
            self.assertEqual(report.find_daily_page("journal", TARGET_DATE), ("today", "훈련일지 243일차"))
        self.assertEqual(children.call_args_list, [call("journal"), call("november")])

    def test_plain_toggle_with_zero_padded_month(self):
        root = [month_block("september", "2026년 09월", block_type="toggle")]
        in_september = [daily_block("old", "2026. 9. 7. 훈련일지 170일차")]
        with patch.object(report, "list_children", side_effect=[root, in_september]):
            self.assertEqual(report.find_daily_page("journal", date(2026, 9, 7)), ("old", "훈련일지 170일차"))

    def test_returns_none_when_date_is_missing(self):
        root = [month_block("november", "2026년 11월")]
        in_november = [daily_block("older", "2026. 11. 28. 훈련일지 242일차")]
        with patch.object(report, "list_children", side_effect=[root, in_november]):
            self.assertIsNone(report.find_daily_page("journal", TARGET_DATE))

    def test_propagates_notion_error(self):
        root = [month_block("november", "2026년 11월")]
        error = report.requests.HTTPError("Notion permission denied")
        with patch.object(report, "list_children", side_effect=[root, error]):
            with self.assertRaises(report.requests.HTTPError):
                report.find_daily_page("journal", TARGET_DATE)

    def test_lambda_dry_run_finds_monthly_page_after_cursor(self):
        responses = [
            {"results": [month_block("november", "2026년 11월")], "has_more": False},
            {"results": [], "has_more": True, "next_cursor": "next"},
            {"results": [daily_block("today")], "has_more": False},
            {"results": [], "has_more": False},
            {"icon": None},
        ]
        with (
            TemporaryDirectory() as output,
            patch.object(report, "OUTPUT_DIR", Path(output)),
            patch.object(report, "notion_request", side_effect=responses) as request,
            patch.object(report, "build_pdf") as build_pdf,
            patch.object(report, "send_email") as send_email,
            patch.object(report, "send_error_alert") as send_error_alert,
        ):
            result = report.lambda_handler({"date": "2026-11-30", "dry_run": True}, None)

        self.assertEqual(result["attachment"], "2026 11 30 훈련일지 243일차.pdf")
        self.assertTrue(result["dry_run"])
        build_pdf.assert_called_once_with("2026. 11. 30.", "훈련일지 243일차", [], Path(output) / result["attachment"], icon=None)
        send_email.assert_not_called()
        send_error_alert.assert_not_called()
        self.assertEqual(request.call_args_list, [
            call("GET", "/blocks/journal/children", params={"page_size": 100}),
            call("GET", "/blocks/november/children", params={"page_size": 100}),
            call("GET", "/blocks/november/children", params={"page_size": 100, "start_cursor": "next"}),
            call("GET", "/blocks/today/children", params={"page_size": 100}),
            call("GET", "/pages/today", timeout=(3, 5), attempts=1),
        ])
