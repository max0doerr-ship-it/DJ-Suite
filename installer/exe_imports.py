"""Written by installer/exe_deps.py: every module fxbox, Segue and QueSet import, so
PyInstaller packs them into Setwing.exe. Don't edit: run `python installer/exe_deps.py`."""
# flake8: noqa
# fmt: off

try:
    import aalink
except Exception:
    pass
try:
    from aalink import Link
except Exception:
    pass
try:
    import argparse
except Exception:
    pass
try:
    import asyncio
except Exception:
    pass
try:
    import av
except Exception:
    pass
try:
    import base64
except Exception:
    pass
try:
    import bisect
except Exception:
    pass
try:
    import collections
except Exception:
    pass
try:
    from collections import Counter
except Exception:
    pass
try:
    from collections import defaultdict
except Exception:
    pass
try:
    from concurrent import futures
except Exception:
    pass
try:
    from concurrent.futures import ProcessPoolExecutor
except Exception:
    pass
try:
    from concurrent.futures import as_completed
except Exception:
    pass
try:
    import contextlib
except Exception:
    pass
try:
    from contextlib import contextmanager
except Exception:
    pass
try:
    import copy
except Exception:
    pass
try:
    import ctypes
except Exception:
    pass
try:
    from ctypes import windll
except Exception:
    pass
try:
    from ctypes import wintypes
except Exception:
    pass
try:
    import dataclasses
except Exception:
    pass
try:
    from dataclasses import asdict
except Exception:
    pass
try:
    from dataclasses import dataclass
except Exception:
    pass
try:
    from dataclasses import field
except Exception:
    pass
try:
    from dataclasses import replace
except Exception:
    pass
try:
    import datetime
except Exception:
    pass
try:
    import faulthandler
except Exception:
    pass
try:
    import functools
except Exception:
    pass
try:
    from functools import lru_cache
except Exception:
    pass
try:
    import gc
except Exception:
    pass
try:
    import gzip
except Exception:
    pass
try:
    import hashlib
except Exception:
    pass
try:
    import html
except Exception:
    pass
try:
    from http import client
except Exception:
    pass
try:
    from http import server
except Exception:
    pass
try:
    from http.server import BaseHTTPRequestHandler
except Exception:
    pass
try:
    from http.server import ThreadingHTTPServer
except Exception:
    pass
try:
    import importlib
except Exception:
    pass
try:
    from importlib import util
except Exception:
    pass
try:
    import io
except Exception:
    pass
try:
    import ipaddress
except Exception:
    pass
try:
    import json
except Exception:
    pass
try:
    import logging
except Exception:
    pass
try:
    from logging import handlers
except Exception:
    pass
try:
    from logging.handlers import RotatingFileHandler
except Exception:
    pass
try:
    import math
except Exception:
    pass
try:
    import mido
except Exception:
    pass
try:
    from mido.backends import backend
except Exception:
    pass
try:
    from mido.backends import rtmidi
except Exception:
    pass
try:
    import multiprocessing
except Exception:
    pass
try:
    import mutagen
except Exception:
    pass
try:
    from mutagen import MutagenError
except Exception:
    pass
try:
    from mutagen import aiff
except Exception:
    pass
try:
    from mutagen.aiff import AIFF
except Exception:
    pass
try:
    from mutagen import flac
except Exception:
    pass
try:
    from mutagen.flac import FLAC
except Exception:
    pass
try:
    from mutagen import id3
except Exception:
    pass
try:
    from mutagen.id3 import GEOB
except Exception:
    pass
try:
    from mutagen.id3 import ID3
except Exception:
    pass
try:
    from mutagen.id3 import ID3NoHeaderError
except Exception:
    pass
try:
    from mutagen import mp3
except Exception:
    pass
try:
    from mutagen.mp3 import MP3
except Exception:
    pass
try:
    from mutagen import mp4
except Exception:
    pass
try:
    from mutagen.mp4 import AtomDataType
except Exception:
    pass
try:
    from mutagen.mp4 import MP4
except Exception:
    pass
try:
    from mutagen.mp4 import MP4FreeForm
except Exception:
    pass
try:
    from mutagen import wave
except Exception:
    pass
try:
    from mutagen.wave import WAVE
except Exception:
    pass
try:
    import numpy
except Exception:
    pass
try:
    import os
except Exception:
    pass
try:
    import pathlib
except Exception:
    pass
try:
    from pathlib import Path
except Exception:
    pass
try:
    import platform
except Exception:
    pass
try:
    import queue
except Exception:
    pass
try:
    import random
except Exception:
    pass
try:
    import re
except Exception:
    pass
try:
    import rtmidi
except Exception:
    pass
try:
    import runpy
except Exception:
    pass
try:
    import scipy
except Exception:
    pass
try:
    from scipy import fft
except Exception:
    pass
try:
    from scipy import ndimage
except Exception:
    pass
try:
    from scipy.ndimage import uniform_filter1d
except Exception:
    pass
try:
    from scipy import signal
except Exception:
    pass
try:
    from scipy.signal import butter
except Exception:
    pass
try:
    from scipy.signal import sosfilt
except Exception:
    pass
try:
    from scipy.signal import sosfiltfilt
except Exception:
    pass
try:
    import secrets
except Exception:
    pass
try:
    import shutil
except Exception:
    pass
try:
    import socket
except Exception:
    pass
try:
    import socketserver
except Exception:
    pass
try:
    import sounddevice
except Exception:
    pass
try:
    import sqlite3
except Exception:
    pass
try:
    import struct
except Exception:
    pass
try:
    import subprocess
except Exception:
    pass
try:
    import sys
except Exception:
    pass
try:
    import tempfile
except Exception:
    pass
try:
    import threading
except Exception:
    pass
try:
    import time
except Exception:
    pass
try:
    import tkinter
except Exception:
    pass
try:
    from tkinter import filedialog
except Exception:
    pass
try:
    from tkinter import font
except Exception:
    pass
try:
    from tkinter import messagebox
except Exception:
    pass
try:
    from tkinter import simpledialog
except Exception:
    pass
try:
    from tkinter import ttk
except Exception:
    pass
try:
    import tkinterdnd2
except Exception:
    pass
try:
    from tkinterdnd2 import DND_FILES
except Exception:
    pass
try:
    from tkinterdnd2 import TkinterDnD
except Exception:
    pass
try:
    import traceback
except Exception:
    pass
try:
    import types
except Exception:
    pass
try:
    import typing
except Exception:
    pass
try:
    from typing import Any
except Exception:
    pass
try:
    from typing import Callable
except Exception:
    pass
try:
    from typing import Iterator
except Exception:
    pass
try:
    from urllib import error
except Exception:
    pass
try:
    from urllib import parse
except Exception:
    pass
try:
    from urllib.parse import parse_qs
except Exception:
    pass
try:
    from urllib.parse import quote
except Exception:
    pass
try:
    from urllib.parse import urlparse
except Exception:
    pass
try:
    from urllib.parse import urlsplit
except Exception:
    pass
try:
    from urllib import request
except Exception:
    pass
try:
    import uuid
except Exception:
    pass
try:
    import warnings
except Exception:
    pass
try:
    import wave
except Exception:
    pass
try:
    import webbrowser
except Exception:
    pass
try:
    import webview
except Exception:
    pass
try:
    from webview.platforms import winforms
except Exception:
    pass
try:
    from webview.platforms.winforms import BrowserView
except Exception:
    pass
try:
    from webview import window
except Exception:
    pass
try:
    from webview.window import FixPoint
except Exception:
    pass
try:
    import winreg
except Exception:
    pass
try:
    import winsound
except Exception:
    pass
try:
    from xml.dom import minidom
except Exception:
    pass
try:
    from xml.etree import ElementTree
except Exception:
    pass
try:
    from xml.sax import saxutils
except Exception:
    pass
try:
    from xml.sax.saxutils import quoteattr
except Exception:
    pass
try:
    import zipfile
except Exception:
    pass
try:
    import zlib
except Exception:
    pass
