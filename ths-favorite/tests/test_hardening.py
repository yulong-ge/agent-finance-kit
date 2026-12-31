import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import api
import constant
from exceptions import THSAPIError
from storage import write_cookie_cache


class ThsHardeningTest(unittest.TestCase):
    def test_market_helpers_raise_value_error_on_empty_input(self):
        with self.assertRaises(ValueError):
            constant.market_code("")
        with self.assertRaises(ValueError):
            constant.market_abbr("")

    @patch("api.requests.get")
    def test_download_self_stocks_v2_raises_api_error_on_non_json(self, mock_get):
        mock_get.return_value = Mock(
            json=Mock(side_effect=ValueError("invalid json")),
            raise_for_status=Mock(),
        )
        with self.assertRaises(THSAPIError):
            api.download_self_stocks_v2({"userid": "1"})

    def test_decode_detail_blob_raises_api_error_on_invalid_payload(self):
        with self.assertRaises(THSAPIError):
            api._decode_detail_blob("%%%not-base64%%%")

    def test_write_cookie_cache_uses_private_permissions(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            cache_path = Path(tmpdir) / "cookies.json"
            write_cookie_cache(str(cache_path), "credentials::demo", {"sessionid": "placeholder"})
            if os.name == "posix":
                mode = stat.S_IMODE(cache_path.stat().st_mode)
                self.assertEqual(mode, 0o600)


if __name__ == "__main__":
    unittest.main()
