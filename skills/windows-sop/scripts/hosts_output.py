"""CLI／stdio 的輸出固定 UTF-8，不受父程序的 Windows code page 影響。"""
import sys


def utf8_output():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
