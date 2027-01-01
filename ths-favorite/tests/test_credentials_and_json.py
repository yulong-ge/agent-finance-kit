import argparse
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import main
from exceptions import THSAPIError
from models import StockGroup, StockItem


class CredentialsAndJsonCliTest(unittest.TestCase):
    def test_load_credentials_file_valid_and_rejects_placeholders(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            valid = Path(tmpdir) / "creds.json"
            valid.write_text(json.dumps({"username": "u1", "password": "p1"}), encoding="utf-8")
            self.assertEqual(main._load_credentials_file(str(valid)), ("u1", "p1"))

            placeholder = Path(tmpdir) / "placeholder.json"
            placeholder.write_text(
                json.dumps({"username": "your_phone_or_account", "password": "your_password_here"}),
                encoding="utf-8",
            )
            with self.assertRaises(THSAPIError):
                main._load_credentials_file(str(placeholder))

            with self.assertRaises(THSAPIError):
                main._load_credentials_file(str(Path(tmpdir) / "missing.json"))

    def test_list_groups_and_self_list_json_output(self):
        manager = Mock()
        manager.get_all_groups.return_value = {
            "观察池": StockGroup(
                name="观察池",
                group_id="0_1001",
                items=[StockItem(code="600519", market="SH"), StockItem(code="000001", market="SZ")],
            ),
        }
        with patch("main.print") as mock_print:
            main.list_groups(manager, json_output=True)
        payload = json.loads(mock_print.call_args.args[0])
        self.assertEqual(payload, {"groups": {"观察池": {"group_id": "0_1001", "items": ["000001.SZ", "600519.SH"]}}})

        manager.get_self_stocks.return_value = StockGroup(
            name="我的自选",
            group_id="__selfstock__",
            items=[StockItem(code="300750", market="SZ")],
        )
        with patch("main.print") as mock_print:
            main.handle_self_command(manager, argparse.Namespace(self_command="list", json=True))
        self_payload = json.loads(mock_print.call_args.args[0])
        self.assertEqual(self_payload["group_id"], "__selfstock__")
        self.assertEqual(self_payload["items"], ["300750.SZ"])

    def test_parser_accepts_credentials_file_and_json_flag(self):
        parser = main.build_parser()
        args = parser.parse_args(["--credentials-file", "creds.json", "list", "--json"])
        main.apply_global_defaults(args)
        self.assertEqual(args.credentials_file, "creds.json")
        self.assertTrue(args.json)


if __name__ == "__main__":
    unittest.main()
