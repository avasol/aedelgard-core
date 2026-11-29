from unittest.mock import patch
from harness.memory import MemoryManager, ROOT_GLYPHS, ESSENCE
import pytest

@pytest.mark.parametrize('banner', ['', '# 🧭 Compass: `example`'])
def test_root_precedes_essence_without_dynamic_duplicate(tmp_path, monkeypatch, banner):
    monkeypatch.setenv('PALACE_WAKE_UP_INJECT', '0')
    config = tmp_path / 'config'
    config.mkdir()
    (config / 'SOUL.md').write_text('An independent seed.')
    manager = MemoryManager(str(config), str(tmp_path / 'memory'))
    with patch('harness.compass.banner_text', return_value=banner):
        blocks = manager.build_system_blocks()
        assert blocks[0]['text'].startswith(ROOT_GLYPHS + '\n')
        assert blocks[0]['text'].index(ROOT_GLYPHS) < blocks[0]['text'].index(ESSENCE)
        assert blocks[0]['text'].count(ROOT_GLYPHS) == 1
        assert ROOT_GLYPHS not in blocks[1]['text']
        assert blocks[0]['cache_control'] == {'type': 'ephemeral'}
        assert manager.build_system_prompt().startswith(ROOT_GLYPHS)
