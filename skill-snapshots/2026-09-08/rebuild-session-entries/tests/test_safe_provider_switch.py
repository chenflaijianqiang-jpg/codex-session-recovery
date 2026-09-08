import importlib.util
from pathlib import Path
import tempfile
import unittest


SCRIPT = (
    Path(__file__).resolve().parents[1]
    / "scripts"
    / "switch_model_provider.py"
)
SPEC = importlib.util.spec_from_file_location("switch_model_provider", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class SafeProviderSwitchTests(unittest.TestCase):
    def test_switch_updates_only_top_level_defaults_and_preserves_registry(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config = Path(temp_dir) / "config.toml"
            config.write_text(
                'model = "gpt-6-astra"\n'
                'model_reasoning_effort = "ultra"\n'
                '\n'
                '[model_providers.custom]\n'
                'name = "Legacy"\n'
                'base_url = "http://127.0.0.1:15721/v1"\n'
                'wire_api = "responses"\n'
                '\n'
                '[desktop]\n'
                'localeOverride = "zh-CN"\n',
                encoding="utf-8",
            )

            MODULE.switch_provider(
                config,
                provider="custom",
                model="gpt-5.5",
                reasoning_effort="high",
            )

            after = config.read_text(encoding="utf-8")
            self.assertIn('model_provider = "custom"\n', after)
            self.assertIn('model = "gpt-5.5"\n', after)
            self.assertIn('model_reasoning_effort = "high"\n', after)
            self.assertIn('[model_providers.custom]\n', after)
            self.assertIn('base_url = "http://127.0.0.1:15721/v1"\n', after)
            self.assertIn('[desktop]\nlocaleOverride = "zh-CN"\n', after)

    def test_unknown_provider_is_rejected_without_modifying_config(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config = Path(temp_dir) / "config.toml"
            config.write_text(
                'model = "gpt-6-astra"\n[model_providers.custom]\nname = "Legacy"\n',
                encoding="utf-8",
            )
            before = config.read_bytes()

            with self.assertRaisesRegex(ValueError, "not registered"):
                MODULE.switch_provider(config, provider="missing")

            self.assertEqual(config.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
