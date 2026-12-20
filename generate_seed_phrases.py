#!/usr/bin/env python3
"""
Generate BIP39 compliant 12-word seed phrases (English only) and save to CSV.
Uses the mnemonic library for proper entropy generation.
"""

import csv
import os
import sys
from typing import List
from pathlib import Path

try:
    from mnemonic import Mnemonic
except ImportError:
    print("Installing mnemonic...")
    import subprocess
    subprocess.check_call([sys.executable, "-m", "pip", "install", "mnemonic"])
    from mnemonic import Mnemonic


def generate_seed_phrases(count: int) -> List[str]:
    """
    Generate BIP39 compliant 12-word English seed phrases.
    
    Args:
        count: Number of seed phrases to generate
        
    Returns:
        List of seed phrase strings
    """
    mnemo = Mnemonic("english")
    phrases = []
    
    for _ in range(count):
        # 128 bits entropy = 16 bytes for 12 words
        entropy = os.urandom(16)
        phrase = mnemo.to_mnemonic(entropy)
        phrases.append(phrase)
    
    return phrases


def save_to_csv(phrases: List[str], filepath: str):
    """Save seed phrases to CSV with index column."""
    filepath = Path(filepath)
    filepath.parent.mkdir(parents=True, exist_ok=True)
    
    with open(filepath, 'w', newline='', encoding='utf-8') as f:
        writer = csv.writer(f)
        writer.writerow(['index', 'seed_phrase'])
        for i, phrase in enumerate(phrases, 1):
            writer.writerow([i, phrase])
    
    print(f"Saved {len(phrases)} seed phrases to {filepath}")


def main():
    import argparse
    
    parser = argparse.ArgumentParser(description="Generate BIP39 12-word English seed phrases")
    parser.add_argument('-n', '--count', type=int, default=10, help='Number of phrases to generate (default: 10)')
    parser.add_argument('-o', '--output', type=str, default='generated_seed_phrases.csv',
                        help='Output CSV file (default: generated_seed_phrases.csv)')
    
    args = parser.parse_args()
    
    print(f"Generating {args.count} seed phrases (12 words, English)...")
    
    phrases = generate_seed_phrases(args.count)
    save_to_csv(phrases, args.output)
    
    # Print first few for verification
    print("\nFirst 3 generated phrases:")
    for i, phrase in enumerate(phrases[:3], 1):
        print(f"  {i}. {phrase}")


if __name__ == "__main__":
    main()