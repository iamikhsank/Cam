#!/usr/bin/env python3
"""
safe_fix_pipeline.py - Safely disable VideoCache in pipeline.py
"""

import re
import sys

def fix_pipeline():
    """Fix pipeline.py by disabling cache methods."""
    
    try:
        with open('pipeline.py', 'r', encoding='utf-8') as f:
            content = f.read()
    except FileNotFoundError:
        print("Error: pipeline.py not found")
        print("Run this script from project root directory")
        return False
    
    # Backup
    with open('pipeline.py.backup', 'w', encoding='utf-8') as f:
        f.write(content)
    print("✓ Backup created: pipeline.py.backup")
    
    # Fix 1: Disable _load_cache - add early return after docstring
    pattern1 = r'(def _load_cache\(self, video_url: str\) -> Dict \| None:\s*"""[^"]*""")'
    replacement1 = r'\1\n        return None  # Cache disabled due to schema change'
    
    if re.search(pattern1, content):
        content = re.sub(pattern1, replacement1, content, count=1)
        print("✓ _load_cache method disabled")
    else:
        print("⚠ Could not find _load_cache method")
    
    # Fix 2: Disable _save_cache - add early return after docstring
    pattern2 = r'(def _save_cache\([^)]+\) -> None:\s*"""[^"]*""")'
    replacement2 = r'\1\n        pass  # Cache disabled due to schema change'
    
    if re.search(pattern2, content):
        content = re.sub(pattern2, replacement2, content, count=1)
        print("✓ _save_cache method disabled")
    else:
        print("⚠ Could not find _save_cache method")
    
    # Write fixed content
    with open('pipeline.py', 'w', encoding='utf-8') as f:
        f.write(content)
    
    # Verify syntax
    try:
        compile(content, 'pipeline.py', 'exec')
        print("✓ Syntax valid")
        return True
    except SyntaxError as e:
        print(f"✗ Syntax error: {e}")
        print("Restoring backup...")
        with open('pipeline.py.backup', 'r', encoding='utf-8') as f:
            backup = f.read()
        with open('pipeline.py', 'w', encoding='utf-8') as f:
            f.write(backup)
        return False

if __name__ == '__main__':
    print("=" * 50)
    print("SAFE FIX: Disable VideoCache in pipeline.py")
    print("=" * 50)
    print()
    
    if fix_pipeline():
        print()
        print("=" * 50)
        print("✓ Pipeline fixed successfully")
        print("=" * 50)
        print()
        print("Next step: Test job processing")
        print("  python3 sample_job.py --job-id 2")
        sys.exit(0)
    else:
        print()
        print("=" * 50)
        print("✗ Fix failed - backup restored")
        print("=" * 50)
        print()
        print("Please fix manually:")
        print("1. Edit pipeline.py")
        print("2. Find _load_cache method (~line 598)")
        print("3. Add 'return None' after docstring")
        print("4. Find _save_cache method (~line 618)")
        print("5. Add 'pass' after docstring")
        sys.exit(1)