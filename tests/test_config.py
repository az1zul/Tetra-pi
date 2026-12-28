import tempfile
import unittest
from pathlib import Path

from tetra_pi.config import ConfigError, load_config, validate_config


class ConfigTests(unittest.TestCase):
    def write_config(self, content: str) -> Path:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "config.toml"
        path.write_text(content, encoding="utf-8")
        return path

    def test_load_disabled_pipeline(self):
        path = self.write_config('''
[service]
log_level = "INFO"
[[pipelines]]
name = "rx"
enabled = false
commands = [["not-installed-command"]]
''')
        config = load_config(path)
        self.assertEqual(len(config.pipelines), 1)
        self.assertEqual(config.enabled_pipelines, ())
        self.assertEqual(validate_config(config), [])

    def test_duplicate_pipeline_name_rejected(self):
        path = self.write_config('''
[[pipelines]]
name = "rx"
[[pipelines]]
name = "rx"
''')
        with self.assertRaises(ConfigError):
            load_config(path)

    def test_enabled_pipeline_requires_executable(self):
        path = self.write_config('''
[[pipelines]]
name = "rx"
enabled = true
commands = [["definitely-not-a-real-tetra-pi-command"]]
''')
        errors = validate_config(load_config(path))
        self.assertTrue(any("program tidak dijumpai" in error for error in errors))

    def test_missing_environment_variable_is_reported(self):
        path = self.write_config('''
[[pipelines]]
name = "rx"
enabled = true
commands = [["/bin/echo", "${MISSING_TETRA_PI_VARIABLE}"]]
''')
        errors = validate_config(load_config(path))
        self.assertTrue(any("belum ditetapkan" in error for error in errors))

    def test_bad_restart_policy_rejected(self):
        path = self.write_config('''
[[pipelines]]
name = "rx"
restart = "sometimes"
''')
        with self.assertRaises(ConfigError):
            load_config(path)

    def test_udp_readiness_port_is_validated(self):
        path = self.write_config('''
[[pipelines]]
name = "telive"
ready_udp_port = 7379
ready_timeout_seconds = 30
''')
        config = load_config(path)
        self.assertEqual(config.pipelines[0].ready_udp_port, 7379)
        self.assertEqual(config.pipelines[0].ready_timeout_seconds, 30.0)

    def test_bad_udp_readiness_port_rejected(self):
        path = self.write_config('''
[[pipelines]]
name = "telive"
ready_udp_port = 70000
''')
        with self.assertRaises(ConfigError):
            load_config(path)

    def test_enabled_dependency_must_be_listed_first(self):
        path = self.write_config('''
[[pipelines]]
name = "receiver"
enabled = true
requires = ["telive"]
commands = [["/bin/true"]]
[[pipelines]]
name = "telive"
enabled = true
commands = [["/bin/true"]]
''')
        errors = validate_config(load_config(path))
        self.assertTrue(any("mesti disenaraikan sebelum" in error for error in errors))

    def test_enabled_pipeline_requires_declared_dependency_to_be_enabled(self):
        path = self.write_config('''
[[pipelines]]
name = "telive"
enabled = false
[[pipelines]]
name = "receiver"
enabled = true
requires = ["telive"]
commands = [["/bin/true"]]
''')
        errors = validate_config(load_config(path))
        self.assertTrue(any("memerlukan pipeline 'telive' diaktifkan" in error for error in errors))

    def test_receiver_sync_log_path_is_loaded_and_expanded_for_validation(self):
        path = self.write_config('''
[[pipelines]]
name = "receiver"
enabled = true
commands = [["/bin/true"]]
sync_log_file = "${TETRA_PI_DATA_DIR}/receiver-sync.log"
''')
        config = load_config(path)
        self.assertEqual(
            config.pipelines[0].sync_log_file,
            "${TETRA_PI_DATA_DIR}/receiver-sync.log",
        )
        errors = validate_config(config)
        self.assertTrue(any("TETRA_PI_DATA_DIR" in error for error in errors))

    def test_raw_and_filtered_receiver_logs_cannot_be_enabled_together(self):
        path = self.write_config('''
[[pipelines]]
name = "receiver"
commands = [["/bin/true"]]
stderr_log_file = "/tmp/receiver.log"
sync_log_file = "/tmp/receiver-sync.log"
''')
        with self.assertRaisesRegex(ConfigError, "serentak"):
            load_config(path)


if __name__ == "__main__":
    unittest.main()
