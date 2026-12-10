"""YAML 主数据容灾的源码契约测试。

main.py 依赖 AstrBot 运行时，当前测试不直接导入主模块；这里约束
主数据加载/备份恢复链路的关键形态，防止恢复逻辑退回会覆盖数据的实现。
"""

import unittest
from pathlib import Path


from _contract_test_utils import method_source as _function_source


class TestYamlResilienceContracts(unittest.TestCase):
    def test_init_env_does_not_create_empty_data_file_before_load(self):
        body = _function_source("_init_env")
        self.assertIn("DATA_DIR.mkdir", body)
        self.assertIn("BACKUP_DIR.mkdir", body)
        self.assertNotIn("atomic_write_yaml(DATA_FILE", body)

    def test_load_data_uses_sentinel_and_blocks_overwrite_on_read_failure(self):
        body = _function_source("_load_data")
        self.assertIn("load_failed = object()", body)
        self.assertIn("data_file_existed = DATA_FILE.exists()", body)
        self.assertIn("load_yaml_or_default(DATA_FILE, load_failed)", body)
        self.assertIn("if data is load_failed and not DATA_FILE.exists():", body)
        self.assertIn("self._try_restore_backup()", body)
        self.assertIn("if data is load_failed:", body)
        self.assertIn("self._data_load_failed = True", body)
        self.assertIn("已阻止后续自动覆盖", body)
        self.assertIn("if data_file_existed:", body)
        self.assertIn("拒绝初始化空文件", body)

    def test_existing_empty_main_yaml_triggers_restore_before_applying(self):
        body = _function_source("_load_data")
        empty_check = "if data_file_existed and data is None:"
        structure_check = "if data is not None and not self._is_valid_pet_data_yaml(data):"
        apply_data = "self._apply_loaded_pet_data(data)"
        self.assertIn(empty_check, body)
        self.assertIn("主数据文件为空", body)
        self.assertIn("self._try_restore_backup()", body)
        self.assertLess(body.index(empty_check), body.index(structure_check))
        self.assertLess(body.index(empty_check), body.index(apply_data))

    def test_load_data_validates_main_yaml_structure_before_applying(self):
        body = _function_source("_load_data")
        structure_check = "if data is not None and not self._is_valid_pet_data_yaml(data):"
        apply_data = "self._apply_loaded_pet_data(data)"
        self.assertIn(structure_check, body)
        self.assertIn("主数据文件结构无效", body)
        self.assertIn("self._try_restore_backup()", body)
        self.assertIn("self._data_load_failed = True", body)
        self.assertLess(body.index(structure_check), body.index(apply_data))

    def test_restore_backup_iterates_backups_and_validates_before_writeback(self):
        body = _function_source("_try_restore_backup")
        self.assertIn("for backup_file in backup_files:", body)
        self.assertIn("load_yaml_or_default(backup_file, load_failed)", body)
        self.assertIn("continue", body)
        self.assertIn("self._is_valid_pet_data_yaml(data)", body)
        self.assertLess(body.index("self._is_valid_pet_data_yaml(data)"), body.index("atomic_write_yaml(DATA_FILE"))
        self.assertIn("self._data_load_failed = False", body)

    def test_save_paths_refuse_to_overwrite_after_load_failure(self):
        save_body = _function_source("_save_data")
        write_body = _function_source("_write_data_file")
        self.assertIn("if self._data_load_failed:", save_body)
        self.assertIn("拒绝同步保存以避免覆盖原始数据", save_body)
        self.assertIn("if self._data_load_failed:", write_body)
        self.assertIn("拒绝异步保存以避免覆盖原始数据", write_body)


if __name__ == "__main__":
    unittest.main()
