#!/usr/bin/env python3
"""Build a local Novum library from the Obsidian vault and Google Sheets."""
import argparse
import subprocess
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
novum_folder = Path('Learn', 'Learn - Christian', 'Christian - Novum')
default_source = root.parent / 'compaulo-codex' / novum_folder
if not default_source.is_dir():
    icloud_vault = Path.home() / 'Library' / 'Mobile Documents' / 'iCloud~md~obsidian' / 'Documents' / 'codex'
    icloud_source = icloud_vault / novum_folder
    if icloud_source.is_dir():
        default_source = icloud_source

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--source', type=Path, default=default_source, help='Path to the Christian - Novum vault folder')
parser.add_argument('--sheets-workbook', type=Path, help='Use a downloaded XLSX workbook for an offline build')
args = parser.parse_args()
if not args.source.is_dir():
    parser.error('Vault folder not found. Pass --source /path/to/Christian-Novum')
command = [sys.executable, str(root / 'scripts' / 'build-novum.py'), str(args.source), str(root / 'site')]
command += ['--sheets-workbook', str(args.sheets_workbook)] if args.sheets_workbook else ['--google-sheets']
subprocess.run(command, check=True)
print(f'Open {root / "index.html"} to view Novum.')
