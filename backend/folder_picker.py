"""Native folder chooser, kept in a separate GUI main thread/process."""
import argparse
import json
import sys


def main():
    from tkinter import Tk, filedialog
    parser = argparse.ArgumentParser()
    parser.add_argument('--initial')
    parser.add_argument('--title', default='选择文件夹')
    args = parser.parse_args()
    root = Tk()
    root.withdraw()
    try:
        root.attributes('-topmost', True)
        selected = filedialog.askdirectory(parent=root, title=args.title, initialdir=args.initial, mustexist=True)
        # ASCII JSON avoids the Windows console code page changing Chinese paths.
        print(json.dumps(selected or None), flush=True)
    finally:
        root.destroy()


if __name__ == '__main__':
    main()
