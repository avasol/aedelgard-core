import pytest
from harness import backup_preferences as bp


def test_invitation_only_after_value_and_outside_work(tmp_path):
    assert not bp.invitation_due(tmp_path)
    assert not bp.invitation_due(tmp_path, meaningful_use=True, task_in_progress=True)
    assert bp.invitation_due(tmp_path, meaningful_use=True)
    bp.save(tmp_path, mode='undecided')
    assert not bp.invitation_due(tmp_path, meaningful_use=True)


@pytest.mark.parametrize('mode', ['self_managed', 'cloud', 'dismissed'])
@pytest.mark.parametrize('reminders', [False, True])
def test_choice_stops_acquisition_even_with_reminder_consent(tmp_path, mode, reminders):
    bp.save(tmp_path, mode=mode, reminders_opt_in=reminders)
    assert not bp.invitation_due(tmp_path, meaningful_use=True)
    assert bp.load(tmp_path)['reminders_opt_in'] is reminders


def test_corrupt_preference_is_not_permission_to_prompt(tmp_path):
    (tmp_path / bp.NAME).write_text('corrupt')
    assert not bp.invitation_due(tmp_path, meaningful_use=True)
    assert not bp.load(tmp_path)['reminders_opt_in']


def test_invalid_preferences_preserve_existing_choice(tmp_path):
    bp.save(tmp_path, mode='self_managed')
    with pytest.raises(ValueError):
        bp.save(tmp_path, mode='self_managed', reminders_opt_in='yes')
    assert bp.load(tmp_path)['mode'] == 'self_managed'
    assert not bp.load(tmp_path)['reminders_opt_in']
