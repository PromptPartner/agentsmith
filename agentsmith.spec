# PyInstaller build definition for the standalone AgentSmith CLI.
from pathlib import Path

root = Path(SPECPATH)
datas = [
    (str(root / 'core'), 'core'),
    (str(root / 'profiles'), 'profiles'),
    (str(root / 'config'), 'config'),
    (str(root / 'templates'), 'templates'),
    (str(root / 'skills'), 'skills'),
    (str(root / 'scripts' / 'autonomous-run.py'), 'scripts'),
    # The guard runs as its own Python process from the installed copy, so it ships as files.
    (str(root / 'guard.py'), '.'),
    (str(root / 'guard_core.py'), '.'),
]

a = Analysis(
    ['agentsmith.py'],
    pathex=[str(root)],
    binaries=[],
    datas=datas,
    hiddenimports=['work_graph', 'project_memory', 'config_audit', 'ci_watch', 'cross_check', 'factory', 'risk_map', 'lenses', 'inbox',
                   'guard_core', 'guard_install', 'artifact_audit', 'office_checks', 'eval_stats', 'eval_scenarios', 'checks', 'packs', 'eval_skills', 'plugin_export', 'assistant_targets'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='agentsmith',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
)
