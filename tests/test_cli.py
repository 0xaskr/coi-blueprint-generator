import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from coi_blueprint.cli import main


class CliTests(unittest.TestCase):
    def write_json(self, directory: str, name: str, value: object) -> str:
        path = Path(directory, name)
        path.write_text(json.dumps(value), encoding="utf-8")
        return str(path)

    def test_plan_writes_normalized_json(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            request = self.write_json(directory, "request.json", {"targets": {"A": 1}})
            output = str(Path(directory, "result.json"))
            with patch("coi_blueprint.cli._plan", return_value={"valid": True, "count": 1}):
                self.assertEqual(main(["plan", request, "--output", output]), 0)
            self.assertEqual(
                json.loads(Path(output).read_text(encoding="utf-8")),
                {"count": 1, "valid": True},
            )

    def test_validate_invalid_result_returns_failure(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            blueprint = self.write_json(directory, "blueprint.json", {})
            with patch("coi_blueprint.cli._validate", return_value={"valid": False}):
                self.assertEqual(main(["validate", blueprint]), 1)

    def test_generate_invalid_report_returns_failure(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            request = self.write_json(directory, "request.json", {"targets": {"A": 1}})
            with patch(
                "coi_blueprint.cli._generate",
                return_value={"plan": {"valid": True}, "report": {"valid": False}, "blueprint_code": None},
            ):
                self.assertEqual(main(["generate", request]), 1)

    def test_bad_json_returns_input_error(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, "bad.json")
            path.write_text("{", encoding="utf-8")
            with patch("builtins.print") as printer:
                self.assertEqual(main(["plan", str(path)]), 2)
                self.assertIn("JSON 格式错误", printer.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
