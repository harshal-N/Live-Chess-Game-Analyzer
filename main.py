import sys
import time
import traceback
import ctypes
import shutil
import threading
import queue
import tkinter as tk
from collections import deque
from ctypes import wintypes
from pathlib import Path

# ============================================================
# 1. WINDOWS DPI AWARENESS (must be set before creating windows)
# ============================================================

if sys.platform != "win32":
    raise RuntimeError("This program is designed for Windows.")

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

# ============================================================
# 2. IMPORTS
# ============================================================

import cv2
import mss
import numpy as np
import chess
import chess.engine

from ultralytics import YOLO
from huggingface_hub import hf_hub_download
from pynput import keyboard

# ============================================================
# 3. CONFIGURATION
# ============================================================

MODEL_REPO = "honi05/chess-piece-yolo"
MODEL_FILE = "yolov8n/best.pt"

COUNTDOWN_SECONDS = 12
BOARD_SIZE = 640
# Confidence is raised from 0.20 to reduce low-confidence detections
# on empty squares. A five-frame vote recovers genuine pieces missed once.
YOLO_CONFIDENCE = 0.30
MIN_CHANGED_SQUARE_CONFIDENCE = 0.30

# Board is resized to 640x640, so each square is 80x80 pixels.
# Reject implausibly small/large boxes and detections centred near square edges.
MIN_PIECE_BOX_WIDTH = 13
MIN_PIECE_BOX_HEIGHT = 15
MAX_PIECE_BOX_FRACTION = 1.18
SQUARE_CENTER_MARGIN = 0.12

# Live temporal consensus: a piece should be visible in several separate frames.
LIVE_FRAME_WINDOW = 5
LIVE_MIN_PIECE_VOTES = 4
LIVE_MIN_AVERAGE_CONFIDENCE = 0.36
LIVE_HIGH_CONFIDENCE_VOTES = 3
LIVE_HIGH_CONFIDENCE_THRESHOLD = 0.58
LIVE_CONFLICT_VOTE_MARGIN = 2

# Do not accept unexplained high-confidence pieces on unchanged empty squares.
UNEXPECTED_OCCUPIED_SOFT_CONFIDENCE = 0.45
MAX_UNCHANGED_SOFT_FALSE_POSITIVES = 1
# The detector can produce stable false positives (often bishop-shaped) on
# otherwise empty squares. During legal transition matching, unchanged squares
# are not move evidence. Tolerate a bounded number of these artifacts while
# keeping the moved piece's origin/destination checks strict.
MAX_UNCHANGED_STABLE_ARTIFACTS = 7

# Castling changes FOUR squares (king origin/destination and rook
# origin/destination). YOLO can occasionally miss one destination piece
# while still recognizing the other three squares correctly. The matcher
# may tolerate one uncertain castling square, but never guesses both pieces.
CASTLE_SOFT_CONFLICT_CONFIDENCE = 0.38
MAX_UNCERTAIN_CASTLE_SQUARES_PER_MOVE = 2

# Capture/inference cadence. YOLO is run on one frame per interval.
INFERENCE_INTERVAL = 0.40
STABLE_FRAMES_REQUIRED = 2
PAUSE_POLL_INTERVAL = 0.15
RESUME_SETTLE_SECONDS = 0.75
RETRY_FAILED_POSITION_SECONDS = 1.25

# Stockfish settings
STOCKFISH_FILENAME = "stockfish.exe"
STOCKFISH_TIME_SECONDS = 1.0
STOCKFISH_THREADS = 2
STOCKFISH_HASH_MB = 128
STOCKFISH_MULTIPV = 3

# Floating coach panel dimensions
PANEL_WIDTH = 560
PANEL_HEIGHT = 700
MINI_BOARD_SIZE = 208

# The player selects their colour and board orientation in the startup GUI.
# Stockfish recommendations are shown only after the opponent moves.

# False: White is at the bottom. True: Black is at the bottom.
ROTATE_BOARD_180 = False

# At startup, verify the selected 180-degree orientation against the standard
# starting setup. This prevents a Black-side session from silently analysing
# a mirrored board when the website's orientation differs from the selection.
AUTO_DETECT_BOARD_ORIENTATION = False  # Trust the explicit setup selection; avoids false flips on Black POV.
ORIENTATION_CALIBRATION_FRAMES = 7
ORIENTATION_CALIBRATION_DELAY = 0.20
ORIENTATION_MIN_TYPE_MATCHES = 23
ORIENTATION_MIN_SCORE_MARGIN = 3.0

BASE_DIR = Path(__file__).resolve().parent
FEN_FILE = BASE_DIR / "last_fen.txt"
BOARD_IMAGE_FILE = BASE_DIR / "last_board.jpg"
DETECTION_IMAGE_FILE = BASE_DIR / "last_detection.jpg"
RAW_BOARD_IMAGE_FILE = BASE_DIR / "last_board_raw.jpg"

stop_event = threading.Event()
refresh_requested_event = threading.Event()

# YOLO classes mapped to piece TYPE only for normal move tracking.
PIECE_TYPES = {
    "wP": "p", "wN": "n", "wB": "b", "wR": "r", "wQ": "q", "wK": "k",
    "bP": "p", "bN": "n", "bB": "b", "bR": "r", "bQ": "q", "bK": "k",
}

# Exact FEN symbols used only by the manual board-resynchronization feature.
PIECE_SYMBOLS = {
    "wP": "P", "wN": "N", "wB": "B", "wR": "R", "wQ": "Q", "wK": "K",
    "bP": "p", "bN": "n", "bB": "b", "bR": "r", "bQ": "q", "bK": "k",
}

# Refresh is deliberately more tolerant than normal one-frame tracking.
# It takes multiple batches and automatically retries if the first scan is
# incomplete or produces a chess position that fails validation.
REFRESH_SAMPLE_COUNT = 9
REFRESH_RETRY_BATCH_SIZE = 6
REFRESH_MAX_SAMPLES = 21
REFRESH_SAMPLE_DELAY = 0.22
REFRESH_INITIAL_SETTLE_SECONDS = 0.55
REFRESH_MIN_AVERAGE_CONFIDENCE = 0.34
REFRESH_MIN_VOTE_RATIO = 0.50
REFRESH_MIN_ABSOLUTE_VOTES = 3

# ============================================================
# 4. WINDOWS FOREGROUND WINDOW DETECTION
# ============================================================

user32 = ctypes.WinDLL("user32", use_last_error=True)

user32.GetForegroundWindow.argtypes = []
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.restype = ctypes.c_int
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetClassNameW.restype = ctypes.c_int
user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetAncestor.restype = wintypes.HWND


def get_foreground_info():
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return 0, "", ""

    hwnd_value = int(hwnd)
    title_buffer = ctypes.create_unicode_buffer(512)
    class_buffer = ctypes.create_unicode_buffer(256)

    user32.GetWindowTextW(hwnd, title_buffer, len(title_buffer))
    user32.GetClassNameW(hwnd, class_buffer, len(class_buffer))

    return hwnd_value, title_buffer.value, class_buffer.value


def is_target_chrome_active(target_hwnd, site_keyword, original_title):
    current_hwnd, current_title, _ = get_foreground_info()

    # The floating panel is explicitly created as NOACTIVATE, so it should
    # never replace Chrome as the foreground application.
    if current_hwnd != target_hwnd:
        return False

    # If the Chrome title exposed the site name at selection time, pause when
    # the user switches to a different tab in the same Chrome window.
    if site_keyword:
        return site_keyword in current_title.lower()

    # Fallback for titles that do not contain a recognized website name.
    return current_title == original_title

# ============================================================
# 5. STOCKFISH DISCOVERY AND ENGINE SERVICE
# ============================================================


def find_stockfish_executable():
    candidates = [
        BASE_DIR / STOCKFISH_FILENAME,
        BASE_DIR / "stockfish" / STOCKFISH_FILENAME,
    ]
    candidates.extend(sorted(BASE_DIR.glob("stockfish*.exe")))

    for candidate in candidates:
        if candidate.is_file():
            return str(candidate.resolve())

    path_from_path = shutil.which("stockfish")
    if path_from_path:
        return path_from_path

    raise FileNotFoundError(
        "Stockfish was not found. Download the Windows x86-64 Stockfish build, "
        "extract it, and put its executable beside this Python file as "
        "stockfish.exe."
    )


def choose_player_settings():
    """Large startup wizard for player colour and actual on-screen orientation.

    Player colour and board orientation are deliberately separate choices.
    Auto-detect is the default because a Black player may still view the board
    with White at the bottom (or may have flipped it in Chess.com).
    Returns (player_color, orientation_mode), where orientation_mode is
    'auto', 'white', or 'black'.
    """
    selected = {}
    root = tk.Tk()
    root.title("Chess Analyzer · Setup")
    root.configure(bg="#0B1220")
    root.resizable(False, False)
    root.attributes("-topmost", True)

    screen_width = root.winfo_screenwidth()
    screen_height = root.winfo_screenheight()
    window_width = min(980, max(760, screen_width - 60))
    window_height = min(790, max(650, screen_height - 70))
    x = max(0, (screen_width - window_width) // 2)
    y = max(0, (screen_height - window_height) // 2)
    root.geometry(f"{window_width}x{window_height}+{x}+{y}")
    root.minsize(760, 650)

    bg = "#0B1220"
    card = "#172235"
    card_hover = "#22324B"
    muted = "#9CA3AF"
    white_text = "#F9FAFB"
    green = "#10B981"
    selected_outline = "#34D399"

    side_var = tk.StringVar(value="")
    orientation_var = tk.StringVar(value="auto")
    side_buttons = {}
    orientation_buttons = {}

    outer = tk.Frame(root, bg=bg, padx=34, pady=26)
    outer.pack(fill="both", expand=True)

    tk.Label(
        outer,
        text="CHESS ANALYZER",
        font=("Segoe UI", 25, "bold"),
        fg=white_text,
        bg=bg,
    ).pack(anchor="w")

    tk.Label(
        outer,
        text="Choose your playing colour and how the board currently appears in Chrome.",
        font=("Segoe UI", 12),
        fg="#CBD5E1",
        bg=bg,
        wraplength=window_width - 90,
        justify="left",
    ).pack(anchor="w", pady=(6, 22))

    # --- Step 1: player side -------------------------------------------------
    tk.Label(
        outer,
        text="1. WHICH COLOUR ARE YOU PLAYING?",
        font=("Segoe UI", 14, "bold"),
        fg=white_text,
        bg=bg,
    ).pack(anchor="w", pady=(0, 10))

    side_frame = tk.Frame(outer, bg=bg)
    side_frame.pack(fill="x", pady=(0, 12))

    def refresh_side_buttons():
        current = side_var.get()
        for value, button in side_buttons.items():
            selected_now = value == current
            if value == "white":
                normal_bg, normal_fg = "#E5E7EB", "#111827"
                selected_bg, selected_fg = "#FFFFFF", "#064E3B"
            else:
                normal_bg, normal_fg = "#263449", "#FFFFFF"
                selected_bg, selected_fg = "#111827", "#FFFFFF"
            button.configure(
                bg=selected_bg if selected_now else normal_bg,
                fg=selected_fg if selected_now else normal_fg,
                activebackground=selected_bg if selected_now else card_hover,
                activeforeground=selected_fg if selected_now else white_text,
                relief="solid" if selected_now else "flat",
                bd=3 if selected_now else 1,
                highlightthickness=3 if selected_now else 1,
                highlightbackground=selected_outline if selected_now else "#475569",
                highlightcolor=selected_outline if selected_now else "#475569",
            )
        update_summary()

    def select_side(value):
        side_var.set(value)
        refresh_side_buttons()

    white_button = tk.Button(
        side_frame,
        text="♔  WHITE\n\nI play the white pieces\n\nRecommendations for White",
        command=lambda: select_side("white"),
        font=("Segoe UI Symbol", 16, "bold"),
        justify="center",
        bg="#E5E7EB",
        fg="#111827",
        activebackground="#FFFFFF",
        activeforeground="#064E3B",
        relief="flat",
        bd=1,
        padx=18,
        pady=18,
        height=5,
        cursor="hand2",
        wraplength=max(280, (window_width - 110) // 2),
    )
    white_button.pack(side="left", fill="both", expand=True, padx=(0, 12))
    side_buttons["white"] = white_button

    black_button = tk.Button(
        side_frame,
        text="♚  BLACK\n\nI play the black pieces\n\nRecommendations for Black",
        command=lambda: select_side("black"),
        font=("Segoe UI Symbol", 16, "bold"),
        justify="center",
        bg="#263449",
        fg="#FFFFFF",
        activebackground=card_hover,
        activeforeground="#FFFFFF",
        relief="flat",
        bd=1,
        padx=18,
        pady=18,
        height=5,
        cursor="hand2",
        wraplength=max(280, (window_width - 110) // 2),
    )
    black_button.pack(side="left", fill="both", expand=True, padx=(12, 0))
    side_buttons["black"] = black_button

    # --- Step 2: actual board orientation -----------------------------------
    tk.Label(
        outer,
        text="2. HOW IS THE BOARD DISPLAYED IN CHROME?",
        font=("Segoe UI", 14, "bold"),
        fg=white_text,
        bg=bg,
    ).pack(anchor="w", pady=(14, 8))

    tk.Label(
        outer,
        text="This is separate from the colour you play. Choose the board view on your screen.",
        font=("Segoe UI", 10),
        fg=muted,
        bg=bg,
    ).pack(anchor="w", pady=(0, 9))

    orientation_frame = tk.Frame(outer, bg=bg)
    orientation_frame.pack(fill="x")

    def refresh_orientation_buttons():
        current = orientation_var.get()
        for value, button in orientation_buttons.items():
            selected_now = value == current
            button.configure(
                bg="#164E3B" if selected_now else card,
                fg="#FFFFFF" if selected_now else "#D1D5DB",
                activebackground="#166534" if selected_now else card_hover,
                activeforeground="#FFFFFF",
                relief="solid" if selected_now else "flat",
                bd=2 if selected_now else 1,
                highlightthickness=2 if selected_now else 1,
                highlightbackground=selected_outline if selected_now else "#334155",
            )
        update_summary()

    def select_orientation(value):
        orientation_var.set(value)
        refresh_orientation_buttons()

    orientation_cards = [
        (
            "auto",
            "AUTO-DETECT\n\nRecommended\nThe analyzer checks the piece colours and determines the screen orientation.",
        ),
        (
            "white",
            "WHITE AT BOTTOM\n\nWhite pieces appear along the bottom edge of your screen.",
        ),
        (
            "black",
            "BLACK AT BOTTOM\n\nBlack pieces appear along the bottom edge of your screen.",
        ),
    ]

    for value, text in orientation_cards:
        button = tk.Button(
            orientation_frame,
            text=text,
            command=lambda mode=value: select_orientation(mode),
            font=("Segoe UI", 10, "bold"),
            justify="center",
            wraplength=max(190, (window_width - 110) // 3),
            height=5,
            padx=12,
            pady=12,
            cursor="hand2",
            relief="flat",
            bd=1,
        )
        button.pack(side="left", fill="both", expand=True, padx=5)
        orientation_buttons[value] = button

    # --- Summary and start --------------------------------------------------
    summary = tk.Label(
        outer,
        text="Choose WHITE or BLACK to enable Start.",
        font=("Segoe UI", 11, "bold"),
        fg="#FBBF24",
        bg=card,
        anchor="w",
        padx=14,
        pady=11,
    )
    summary.pack(fill="x", pady=(18, 12))

    def update_summary():
        if "summary" not in locals_for_update:
            return
        chosen_side = side_var.get()
        orientation = orientation_var.get()
        side_label = chosen_side.upper() if chosen_side else "NOT SELECTED"
        orientation_label = {
            "auto": "AUTO-DETECT",
            "white": "WHITE AT BOTTOM",
            "black": "BLACK AT BOTTOM",
        }.get(orientation, orientation.upper())
        summary.configure(
            text=f"YOUR SIDE: {side_label}     |     SCREEN ORIENTATION: {orientation_label}",
            fg=green if chosen_side else "#FBBF24",
        )
        start_button.configure(
            state="normal" if chosen_side in ("white", "black") else "disabled",
            bg="#047857" if chosen_side else "#374151",
        )

    # Use a mutable guard to avoid referencing summary/start before creation.
    locals_for_update = {"ready": True}

    def confirm():
        chosen_side = side_var.get()
        if chosen_side not in ("white", "black"):
            summary.configure(text="Please select WHITE or BLACK first.", fg="#F87171")
            return
        selected["player_color"] = (
            chess.WHITE if chosen_side == "white" else chess.BLACK
        )
        selected["orientation_mode"] = orientation_var.get()
        root.destroy()

    def cancel():
        selected.clear()
        root.destroy()

    start_button = tk.Button(
        outer,
        text="START CHESS ANALYZER",
        command=confirm,
        state="disabled",
        font=("Segoe UI", 15, "bold"),
        fg="#FFFFFF",
        bg="#374151",
        activebackground="#059669",
        activeforeground="#FFFFFF",
        disabledforeground="#9CA3AF",
        relief="flat",
        padx=20,
        pady=15,
        cursor="hand2",
    )
    start_button.pack(fill="x", pady=(0, 8))

    footer = tk.Label(
        outer,
        text="W = White   •   B = Black   •   Enter = Start   •   Esc = Cancel",
        font=("Segoe UI", 9),
        fg=muted,
        bg=bg,
    )
    footer.pack(anchor="w")

    root.protocol("WM_DELETE_WINDOW", cancel)
    root.bind("<w>", lambda _event: select_side("white"))
    root.bind("<W>", lambda _event: select_side("white"))
    root.bind("<b>", lambda _event: select_side("black"))
    root.bind("<B>", lambda _event: select_side("black"))
    root.bind("<Return>", lambda _event: confirm())
    root.bind("<Escape>", lambda _event: cancel())
    root.update_idletasks()
    root.lift()
    root.focus_force()
    try:
        root.grab_set()
    except tk.TclError:
        pass

    refresh_side_buttons()
    refresh_orientation_buttons()
    root.mainloop()

    try:
        if root.winfo_exists():
            root.destroy()
    except tk.TclError:
        pass

    if not selected:
        raise RuntimeError("Player setup was cancelled.")

    return selected["player_color"], selected["orientation_mode"]

def format_evaluation(pov_score, player_color):
    """Format evaluation from the user's playing side's perspective."""
    if pov_score is None:
        return "--"

    player_score = pov_score.pov(player_color)
    mate_in = player_score.mate()

    if mate_in is not None:
        if mate_in > 0:
            return f"M{mate_in}"
        if mate_in < 0:
            return f"-M{abs(mate_in)}"
        return "M0"

    centipawns = player_score.score()
    if centipawns is None:
        return "--"

    return f"{centipawns / 100:+.2f}"


class StockfishService:
    """Runs Stockfish off the capture/UI thread and drops stale searches."""

    def __init__(self, executable):
        self.executable = executable
        self.jobs = queue.Queue(maxsize=1)
        self.results = queue.Queue()
        self.ready_event = threading.Event()
        self.shutdown_event = threading.Event()
        self.lock = threading.Lock()
        self.latest_version = 0
        self.start_error = None
        self.thread = threading.Thread(target=self._worker, daemon=True)

    def start(self):
        self.thread.start()

    def wait_until_ready(self, timeout=25):
        return self.ready_event.wait(timeout)

    def is_latest(self, version):
        with self.lock:
            return version == self.latest_version

    def _clear_pending_jobs(self):
        while True:
            try:
                self.jobs.get_nowait()
            except queue.Empty:
                break

    def invalidate(self):
        """Cancel pending results logically when the opponent is to move."""
        with self.lock:
            self.latest_version += 1
        self._clear_pending_jobs()

    def submit(self, board, player_color):
        """Submit only a position where it is the configured player's turn."""
        if board.turn != player_color:
            self.invalidate()
            return

        if board.is_game_over(claim_draw=True):
            self.invalidate()
            self.results.put({
                "type": "analysis",
                "version": self.latest_version,
                "status": "Game over",
                "player_side": "White" if player_color == chess.WHITE else "Black",
                "lines": [],
            })
            return

        snapshot = board.copy(stack=True)
        previous_fen = None
        last_move_san = None
        if snapshot.move_stack:
            last_move = snapshot.pop()
            last_move_san = snapshot.san(last_move)
            previous_fen = snapshot.fen(en_passant="fen")

        # Keep the exact current position separately from the parent position.
        current_board = board.copy(stack=True)

        with self.lock:
            self.latest_version += 1
            version = self.latest_version

        self._clear_pending_jobs()
        self.jobs.put_nowait((
            version, current_board, player_color,
            previous_fen, last_move_san
        ))

    def get_results(self):
        items = []
        while True:
            try:
                items.append(self.results.get_nowait())
            except queue.Empty:
                return items

    def _worker(self):
        engine = None
        try:
            print("\nStarting Stockfish...")
            engine = chess.engine.SimpleEngine.popen_uci(
                self.executable, timeout=15.0
            )
            supported = {}
            if "Threads" in engine.options:
                supported["Threads"] = STOCKFISH_THREADS
            if "Hash" in engine.options:
                supported["Hash"] = STOCKFISH_HASH_MB
            if supported:
                engine.configure(supported)

            self.results.put({"type": "status", "message": "Stockfish connected"})
            print("Stockfish connected successfully!")
            self.ready_event.set()
        except Exception as exc:
            self.start_error = str(exc)
            self.results.put({"type": "error", "message": f"Stockfish startup failed: {exc}"})
            self.ready_event.set()
            return

        try:
            while not self.shutdown_event.is_set():
                try:
                    job = self.jobs.get(timeout=0.10)
                except queue.Empty:
                    continue
                if job is None:
                    break

                version, board, player_color, previous_fen, last_move_san = job
                if not self.is_latest(version) or board.turn != player_color:
                    continue

                try:
                    infos = engine.analyse(
                        board,
                        chess.engine.Limit(time=STOCKFISH_TIME_SECONDS),
                        multipv=STOCKFISH_MULTIPV,
                    )
                    if isinstance(infos, dict):
                        infos = [infos]

                    lines = []
                    for rank, info in enumerate(infos, start=1):
                        pv = info.get("pv", [])
                        if not pv:
                            continue
                        move = pv[0]
                        if move not in board.legal_moves:
                            continue

                        score = info.get("score")
                        side_score = score.pov(player_color) if score is not None else None
                        mate = side_score.mate() if side_score is not None else None
                        score_cp = (
                            side_score.score(mate_score=100000)
                            if side_score is not None else None
                        )

                        lines.append({
                            "rank": rank,
                            "move": board.san(move),
                            "uci": move.uci(),
                            "evaluation": format_evaluation(score, player_color),
                            "score_cp": score_cp,
                            "mate": mate,
                            "depth": info.get("depth", "--"),
                        })

                    depth_values = [
                        item["depth"] for item in lines
                        if isinstance(item["depth"], int)
                    ]

                    result = {
                        "type": "analysis",
                        "version": version,
                        "status": "Analysis complete",
                        "player_side": "White" if player_color == chess.WHITE else "Black",
                        "fen": board.fen(en_passant="fen"),
                        "previous_fen": previous_fen,
                        "last_move_san": last_move_san,
                        "depth": max(depth_values) if depth_values else "--",
                        "lines": lines,
                    }

                    if self.is_latest(version):
                        self.results.put(result)

                except Exception as exc:
                    if self.is_latest(version):
                        self.results.put({
                            "type": "error",
                            "version": version,
                            "message": f"Stockfish analysis error: {exc}",
                        })
        finally:
            if engine is not None:
                try:
                    engine.quit()
                except Exception:
                    pass

    def close(self):
        self.shutdown_event.set()
        self._clear_pending_jobs()
        try:
            self.jobs.put_nowait(None)
        except queue.Full:
            pass
        self.thread.join(timeout=5.0)

# ============================================================
# 6. FLOATING, ALWAYS-ON-TOP ANALYSIS PANEL
# ============================================================


PIECE_NAMES = {
    chess.PAWN: "pawn",
    chess.KNIGHT: "knight",
    chess.BISHOP: "bishop",
    chess.ROOK: "rook",
    chess.QUEEN: "queen",
    chess.KING: "king",
}
PIECE_GLYPHS = {
    "K": "♔", "Q": "♕", "R": "♖", "B": "♗", "N": "♘", "P": "♙",
    "k": "♚", "q": "♛", "r": "♜", "b": "♝", "n": "♞", "p": "♟",
}
CENTER_SQUARES = {
    chess.D4, chess.E4, chess.D5, chess.E5,
    chess.C4, chess.D3, chess.E3, chess.F4,
    chess.C5, chess.D6, chess.E6, chess.F5,
}
PIECE_VALUES = {
    chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3,
    chess.ROOK: 5, chess.QUEEN: 9, chess.KING: 100,
}


def describe_candidate_move(board, move, player_color):
    """Create a concise, rule-based explanation for a candidate move."""
    piece = board.piece_at(move.from_square)
    if piece is None:
        return "Improves piece activity and coordination."

    side_name = "White" if player_color == chess.WHITE else "Black"
    piece_name = PIECE_NAMES[piece.piece_type]
    from_name = chess.square_name(move.from_square)
    to_name = chess.square_name(move.to_square)
    opponent_color = not player_color
    points = []

    if board.is_castling(move):
        castle_side = "kingside" if chess.square_file(move.to_square) == 6 else "queenside"
        points.append(f"Castles {castle_side}, improving king safety and connecting your rooks.")
    else:
        if board.is_capture(move):
            if board.is_en_passant(move):
                captured_name = "pawn"
            else:
                captured = board.piece_at(move.to_square)
                captured_name = PIECE_NAMES[captured.piece_type] if captured else "piece"
            points.append(f"Captures the opponent's {captured_name} on {to_name}.")

        if move.promotion:
            promoted_name = PIECE_NAMES.get(move.promotion, "piece")
            points.append(f"Promotes your pawn to a {promoted_name}.")

        home_rank = 0 if player_color == chess.WHITE else 7
        if piece.piece_type in (chess.KNIGHT, chess.BISHOP) and chess.square_rank(move.from_square) == home_rank:
            points.append(f"Develops your {piece_name} to an active square.")

        if move.to_square in CENTER_SQUARES:
            points.append(f"Places your {piece_name} on a central square, supporting central control.")

        if board.gives_check(move):
            points.append("Gives check, forcing the opponent to respond to the king threat.")

    after = board.copy(stack=False)
    after.push(move)

    # Detect newly attacked enemy pieces created by this move.
    new_targets = []
    for target_square, target_piece in after.piece_map().items():
        if target_piece.color != opponent_color or target_piece.piece_type == chess.KING:
            continue
        attacked_after = after.is_attacked_by(player_color, target_square)
        attacked_before = board.is_attacked_by(player_color, target_square)
        if attacked_after and not attacked_before:
            new_targets.append((PIECE_VALUES[target_piece.piece_type], target_square, target_piece))

    if new_targets:
        new_targets.sort(key=lambda item: item[0], reverse=True)
        _, target_square, target_piece = new_targets[0]
        target_name = PIECE_NAMES[target_piece.piece_type]
        points.append(
            f"Creates a new attack on the opponent's {target_name} on "
            f"{chess.square_name(target_square)}."
        )

    # Explain when a threatened piece moves to safety.
    if not board.is_castling(move) and board.is_attacked_by(opponent_color, move.from_square):
        if not after.is_attacked_by(opponent_color, move.to_square):
            points.append(f"Moves your {piece_name} away from an attacked square.")

    if not points:
        if piece.piece_type == chess.PAWN:
            points.append("Advances a pawn to support your position and create space.")
        else:
            points.append(
                f"Repositions your {piece_name} from {from_name} to {to_name}, "
                "improving its activity and coordination."
            )

    # Keep the explanation readable in the compact floating window.
    unique = []
    for point in points:
        if point not in unique:
            unique.append(point)
    return " ".join(unique[:3])


def explain_alternative(best_line, alternative_line):
    """Explain the engine's preference using the evaluated score gap."""
    best_mate = best_line.get("mate")
    alt_mate = alternative_line.get("mate")
    best_cp = best_line.get("score_cp")
    alt_cp = alternative_line.get("score_cp")

    if best_mate is not None and alt_mate is None:
        return "The top choice preserves a forced-mate evaluation; this alternative does not show the same forced win."
    if best_mate is None and alt_mate is not None:
        if alt_mate > 0:
            return "This line also shows a forced mate, but Stockfish ranks the top choice higher in its current search."
        return "This line allows a forced mate against your side in the engine's current search."
    if best_mate is not None and alt_mate is not None:
        if best_mate > 0 and alt_mate > 0:
            return f"Both lines show a forced mate; the top choice mates sooner ({best_mate} vs {alt_mate})."
        if best_mate > 0 and alt_mate < 0:
            return "The top choice wins by force; this alternative changes the mating outcome."
        if best_mate < 0 and alt_mate < 0:
            return "Both lines are losing by force; the top choice delays mate longer in the current search."

    if best_cp is None or alt_cp is None:
        return "Stockfish ranks this below the top move; deeper analysis may refine the comparison."

    gap = best_cp - alt_cp
    if gap <= 0:
        return "The evaluations are very close; deeper search may change the ordering."

    pawns = gap / 100.0
    if gap <= 8:
        return f"Nearly equal to the top choice; the engine's difference is only about {pawns:.2f} pawns."
    if gap <= 25:
        return f"Slightly less precise: Stockfish scores it about {pawns:.2f} pawns below the best move."
    if gap <= 60:
        return f"Gives up about {pawns:.2f} pawns compared with the top choice in the current search."
    return f"The engine prefers the best move by about {pawns:.2f} pawns; this line is noticeably less accurate."


def describe_opponent_threats(board, player_color, previous_fen, last_move_san):
    """Give a cautious tactical scan of the opponent's most recent move."""
    opponent_color = not player_color
    opponent_name = "Black" if opponent_color == chess.BLACK else "White"

    last_move_text = (
        f"{opponent_name}'s last move: {last_move_san}."
        if last_move_san else f"Last move by {opponent_name}."
    )

    if board.is_check():
        return last_move_text, "Your king is in check. Choose a move that legally answers the check."

    previous = None
    if previous_fen:
        try:
            previous = chess.Board(previous_fen)
        except ValueError:
            previous = None

    threats = []
    for square, piece in board.piece_map().items():
        if piece.color != player_color or piece.piece_type == chess.KING:
            continue

        attackers_now = board.attackers(opponent_color, square)
        if not attackers_now:
            continue

        defenders_now = board.attackers(player_color, square)
        attackers_before = set()
        if previous is not None and previous.piece_at(square) == piece:
            attackers_before = set(previous.attackers(opponent_color, square))

        new_attack = not attackers_before or len(attackers_now) > len(attackers_before)
        undefended = len(defenders_now) == 0
        value = PIECE_VALUES[piece.piece_type]

        # Surface new pressure first, then high-value undefended pieces.
        if new_attack or undefended:
            threats.append((value, new_attack, undefended, square, piece))

    threats.sort(key=lambda item: (item[1], item[2], item[0]), reverse=True)

    if not threats:
        return last_move_text, (
            "No direct attack on your pieces was identified by the tactical scan. "
            "Still check king safety and loose pieces before moving."
        )

    descriptions = []
    for _, new_attack, undefended, square, piece in threats[:2]:
        piece_name = PIECE_NAMES[piece.piece_type]
        square_name = chess.square_name(square)
        if new_attack and undefended:
            descriptions.append(
                f"New pressure: your {piece_name} on {square_name} is attacked and appears undefended."
            )
        elif new_attack:
            descriptions.append(
                f"New pressure: your {piece_name} on {square_name} is now attacked; check the exchange."
            )
        else:
            descriptions.append(
                f"Your {piece_name} on {square_name} is attacked and appears undefended."
            )

    return last_move_text, " ".join(descriptions)


class AnalysisPanel:
    WIDTH = PANEL_WIDTH
    HEIGHT = PANEL_HEIGHT

    def __init__(self, region, monitor, player_color, board_orientation, refresh_event):
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.configure(bg="#111827")

        self.closed = False
        self.visible = False
        self.paused = False
        self.player_color = player_color
        self.board_orientation = board_orientation
        self.has_analysis = False
        self._drag_origin = None
        self.refresh_event = refresh_event

        x, y, overlaps = self._choose_position(region, monitor)
        self.root.geometry(f"{self.WIDTH}x{self.HEIGHT}+{x}+{y}")
        self._build_widgets()
        self.root.update_idletasks()
        self._make_non_activating()
        self.root.deiconify()
        self.root.attributes("-topmost", True)
        self.root.update_idletasks()
        self.visible = True

        if overlaps:
            print("WARNING: Analysis panel overlaps the board area. Drag its header to reposition it.")

    def _choose_position(self, region, monitor):
        left = int(monitor["left"])
        top = int(monitor["top"])
        right = left + int(monitor["width"])
        bottom = top + int(monitor["height"])

        bx1, by1 = region["left"], region["top"]
        bx2, by2 = bx1 + region["width"], by1 + region["height"]
        margin = 10
        candidates = [
            (bx2 + margin, by1),
            (bx1 - self.WIDTH - margin, by1),
            (bx1, by2 + margin),
            (bx1, by1 - self.HEIGHT - margin),
            (right - self.WIDTH - margin, top + margin),
            (left + margin, top + margin),
        ]
        for x, y in candidates:
            within = x >= left and y >= top and x + self.WIDTH <= right and y + self.HEIGHT <= bottom
            intersects = not (x + self.WIDTH <= bx1 or x >= bx2 or y + self.HEIGHT <= by1 or y >= by2)
            if within and not intersects:
                return x, y, False

        x = max(left, min(right - self.WIDTH, right - self.WIDTH - margin))
        y = max(top, min(bottom - self.HEIGHT, top + margin))
        return x, y, True

    def _make_non_activating(self):
        """Keep the floating panel topmost without taking focus from Chrome."""
        try:
            GA_ROOT = 2
            GWL_EXSTYLE = -20
            WS_EX_TOOLWINDOW = 0x00000080
            WS_EX_NOACTIVATE = 0x08000000
            hwnd = user32.GetAncestor(wintypes.HWND(self.root.winfo_id()), GA_ROOT)
            if not hwnd:
                return

            if hasattr(user32, "GetWindowLongPtrW"):
                get_long = user32.GetWindowLongPtrW
                set_long = user32.SetWindowLongPtrW
                get_long.argtypes = [wintypes.HWND, ctypes.c_int]
                get_long.restype = ctypes.c_ssize_t
                set_long.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
                set_long.restype = ctypes.c_ssize_t
            else:
                get_long = user32.GetWindowLongW
                set_long = user32.SetWindowLongW
                get_long.argtypes = [wintypes.HWND, ctypes.c_int]
                get_long.restype = ctypes.c_long
                set_long.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
                set_long.restype = ctypes.c_long

            style = get_long(hwnd, GWL_EXSTYLE)
            style |= WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
            set_long(hwnd, GWL_EXSTYLE, style)
        except Exception as exc:
            print(f"WARNING: Could not make panel non-activating: {exc}")

    def _bind_drag(self, widget):
        widget.bind("<ButtonPress-1>", self._start_drag)
        widget.bind("<B1-Motion>", self._drag)

    def _build_widgets(self):
        outer = tk.Frame(self.root, bg="#111827", padx=14, pady=10)
        outer.pack(fill="both", expand=True)

        header = tk.Frame(outer, bg="#111827")
        header.pack(fill="x")
        self._bind_drag(header)

        title = tk.Label(
            header, text="CHESS COACH · STOCKFISH",
            font=("Segoe UI", 11, "bold"), fg="#F9FAFB", bg="#111827"
        )
        title.pack(side="left")
        self._bind_drag(title)

        self.side_badge = tk.Label(
            header, text="WHITE", font=("Segoe UI", 8, "bold"),
            fg="#A7F3D0", bg="#064E3B", padx=8, pady=3
        )
        self.side_badge.pack(side="left", padx=10)
        self._bind_drag(self.side_badge)

        close_button = tk.Label(
            header, text="×", font=("Segoe UI", 17, "bold"),
            fg="#F87171", bg="#111827", cursor="hand2"
        )
        close_button.pack(side="right", padx=(8, 0))
        close_button.bind("<Button-1>", lambda _event: stop_event.set())

        self.refresh_button = tk.Button(
            header,
            text="↻ REFRESH BOARD",
            command=self.request_refresh,
            font=("Segoe UI", 8, "bold"),
            fg="#FFFFFF",
            bg="#166534",
            activebackground="#15803D",
            activeforeground="#FFFFFF",
            disabledforeground="#D1D5DB",
            relief="flat",
            bd=0,
            padx=10,
            pady=5,
            cursor="hand2",
        )
        self.refresh_button.pack(side="right")

        self.status_label = tk.Label(
            outer, text="Stockfish connected · Waiting for starting position",
            font=("Segoe UI", 8), fg="#9CA3AF", bg="#111827", anchor="w"
        )
        self.status_label.pack(fill="x", pady=(4, 8))

        top = tk.Frame(outer, bg="#111827")
        top.pack(fill="x")

        self.board_canvas = tk.Canvas(
            top, width=MINI_BOARD_SIZE, height=MINI_BOARD_SIZE,
            bg="#111827", highlightthickness=0
        )
        self.board_canvas.pack(side="left", padx=(0, 12), anchor="n")

        detail = tk.Frame(top, bg="#111827")
        detail.pack(side="left", fill="both", expand=True)

        self.best_heading = tk.Label(
            detail, text="BEST WHITE MOVE", font=("Segoe UI", 8, "bold"),
            fg="#9CA3AF", bg="#111827", anchor="w"
        )
        self.best_heading.pack(fill="x")

        move_row = tk.Frame(detail, bg="#111827")
        move_row.pack(fill="x")
        self.best_move_label = tk.Label(
            move_row, text="--", font=("Segoe UI", 25, "bold"),
            fg="#34D399", bg="#111827", anchor="w"
        )
        self.best_move_label.pack(side="left")

        self.evaluation_label = tk.Label(
            move_row, text="--", font=("Segoe UI", 15, "bold"),
            fg="#F9FAFB", bg="#111827", anchor="e"
        )
        self.evaluation_label.pack(side="right", padx=(8, 0))

        self.uci_label = tk.Label(
            detail, text="UCI: --", font=("Segoe UI", 8),
            fg="#9CA3AF", bg="#111827", anchor="w"
        )
        self.uci_label.pack(fill="x", pady=(0, 6))

        tk.Label(
            detail, text="WHY THIS IS BEST", font=("Segoe UI", 8, "bold"),
            fg="#9CA3AF", bg="#111827", anchor="w"
        ).pack(fill="x")

        self.best_reason_label = tk.Label(
            detail, text="Waiting for a position to analyse.",
            font=("Segoe UI", 8), fg="#E5E7EB", bg="#111827",
            anchor="nw", justify="left", wraplength=295
        )
        self.best_reason_label.pack(fill="x", pady=(3, 0))

        tk.Frame(outer, height=1, bg="#374151").pack(fill="x", pady=7)

        tk.Label(
            outer, text="OPPONENT'S LAST MOVE & THREATS",
            font=("Segoe UI", 8, "bold"), fg="#9CA3AF",
            bg="#111827", anchor="w"
        ).pack(fill="x")

        self.last_move_label = tk.Label(
            outer, text="Last move: --", font=("Segoe UI", 8, "bold"),
            fg="#FBBF24", bg="#111827", anchor="w", justify="left",
            wraplength=520
        )
        self.last_move_label.pack(fill="x", pady=(3, 1))

        self.threat_label = tk.Label(
            outer, text="Tactical scan: --", font=("Segoe UI", 8),
            fg="#E5E7EB", bg="#111827", anchor="w", justify="left",
            wraplength=520
        )
        self.threat_label.pack(fill="x", pady=(0, 5))

        tk.Frame(outer, height=1, bg="#374151").pack(fill="x", pady=6)

        tk.Label(
            outer, text="OTHER CANDIDATES · WHY THEY RANK LOWER",
            font=("Segoe UI", 8, "bold"), fg="#9CA3AF",
            bg="#111827", anchor="w"
        ).pack(fill="x")

        self.alternative_labels = []
        for _ in range(2):
            label = tk.Label(
                outer, text="--", font=("Segoe UI", 8),
                fg="#E5E7EB", bg="#1F2937", padx=8, pady=6,
                anchor="nw", justify="left", wraplength=510
            )
            label.pack(fill="x", pady=(4, 0))
            self.alternative_labels.append(label)

        self.depth_label = tk.Label(
            outer, text="Depth: -- · Evaluations from your side's perspective",
            font=("Segoe UI", 7), fg="#9CA3AF", bg="#111827", anchor="w"
        )
        self.depth_label.pack(fill="x", pady=(6, 0))

    def request_refresh(self):
        """Queue a manual board re-scan on the main capture thread."""
        if self.closed or self.refresh_event.is_set():
            return
        self.refresh_event.set()
        try:
            self.refresh_button.configure(
                state="disabled",
                text="SCANNING...",
                bg="#374151",
            )
        except tk.TclError:
            pass
        self.set_status("REFRESH REQUESTED · Keep the chessboard visible in Chrome")

    def finish_refresh(self, success, message):
        if self.closed:
            return
        try:
            self.refresh_button.configure(
                state="normal",
                text="↻ REFRESH BOARD",
                bg="#166534",
            )
        except tk.TclError:
            pass
        self.set_status(message)

    def _start_drag(self, event):
        self._drag_origin = (
            event.x_root, event.y_root,
            self.root.winfo_x(), self.root.winfo_y()
        )

    def _drag(self, event):
        if not self._drag_origin:
            return
        start_x, start_y, window_x, window_y = self._drag_origin
        new_x = window_x + event.x_root - start_x
        new_y = window_y + event.y_root - start_y
        self.root.geometry(f"+{new_x}+{new_y}")

    def _draw_move_preview(self, board, move):
        canvas = self.board_canvas
        canvas.delete("all")
        size = MINI_BOARD_SIZE
        cell = size / 8
        from_square = move.from_square if move else None
        to_square = move.to_square if move else None

        for row in range(8):
            for col in range(8):
                if self.board_orientation == chess.WHITE:
                    file_index = col
                    rank_index = 7 - row
                else:
                    file_index = 7 - col
                    rank_index = row
                square = chess.square(file_index, rank_index)
                x1, y1 = col * cell, row * cell
                x2, y2 = x1 + cell, y1 + cell

                if square in (from_square, to_square):
                    fill = "#E7D65C" if square == from_square else "#A8D56B"
                else:
                    fill = "#F0D9B5" if (file_index + rank_index) % 2 else "#B58863"

                canvas.create_rectangle(
                    x1, y1, x2, y2, fill=fill, outline=fill
                )

                piece = board.piece_at(square)
                if piece:
                    symbol = piece.symbol()
                    glyph = PIECE_GLYPHS.get(symbol, symbol)
                    colour = "#FFFDF4" if piece.color == chess.WHITE else "#171717"
                    outline = "#282828" if piece.color == chess.WHITE else "#EEE8DC"
                    canvas.create_text(
                        (x1 + x2) / 2, (y1 + y2) / 2,
                        text=glyph, font=("Segoe UI Symbol", 19, "bold"),
                        fill=colour, tags=("piece",)
                    )

        # Outline the move's source and destination squares.
        for square, colour in ((from_square, "#D97706"), (to_square, "#15803D")):
            if square is None:
                continue
            if self.board_orientation == chess.WHITE:
                file_index = chess.square_file(square)
                row = 7 - chess.square_rank(square)
            else:
                file_index = 7 - chess.square_file(square)
                row = chess.square_rank(square)
            col = file_index
            canvas.create_rectangle(
                col * cell + 1, row * cell + 1,
                (col + 1) * cell - 1, (row + 1) * cell - 1,
                outline=colour, width=2
            )

    def set_status(self, message):
        if self.closed:
            return
        self.status_label.configure(text=message)

    def set_player_color(self, player_color):
        self.player_color = player_color
        side_name = "WHITE" if player_color == chess.WHITE else "BLACK"
        self.side_badge.configure(text=side_name)
        self.best_heading.configure(text=f"BEST {side_name} MOVE")

    def set_paused(self, paused):
        self.paused = paused
        if self.closed:
            return
        if paused:
            if self.has_analysis:
                self.set_status("PAUSED · Last recommendations remain visible")
            else:
                self.set_status("PAUSED · Return to your chess tab to resume")
        else:
            self.retain_last_analysis()

    def retain_last_analysis(self):
        if self.closed:
            return
        if self.paused:
            self.set_status("PAUSED · Last recommendations remain visible")
        elif self.has_analysis:
            self.set_status("YOUR LAST RECOMMENDATION · STILL AVAILABLE")
        else:
            if self.player_color == chess.BLACK:
                self.set_status("PLAYING AS BLACK · Waiting for White's first move")
            else:
                self.set_status("PLAYING AS WHITE · Waiting for Black's first move")

    def show_detected_board(self, coloured_matrix, message="BOARD DETECTED · Synchronizing position"):
        """Show a provisional colour-recognized board while FEN sync is pending.

        This is display-only: it does not create or submit a chess position.
        """
        if self.closed or coloured_matrix is None:
            return
        try:
            preview_board = chess.Board(None)
            for row in range(8):
                for col in range(8):
                    symbol = coloured_matrix[row][col]
                    if symbol is not None:
                        preview_board.set_piece_at(
                            chess.square(col, 7 - row),
                            chess.Piece.from_symbol(symbol),
                        )
            self._draw_move_preview(preview_board, None)
            self.set_status(message)
        except Exception as exc:
            print("Provisional board display warning:", exc)

    def set_game_over(self, message):
        if self.closed:
            return
        self.has_analysis = False
        self.set_status(message)
        self.best_move_label.configure(text="Game over")
        self.evaluation_label.configure(text="--")
        self.uci_label.configure(text="UCI: --")
        self.best_reason_label.configure(text="The game has ended; there are no further moves to recommend.")
        self.last_move_label.configure(text="Last move: --")
        self.threat_label.configure(text="Tactical scan: game over")
        self.board_canvas.delete("all")
        for label in self.alternative_labels:
            label.configure(text="--")
        self.depth_label.configure(text="No further move recommendations")

    def set_position(self, fen):
        if self.closed:
            return
        side_name = "WHITE" if self.player_color == chess.WHITE else "BLACK"
        self.set_status(f"{side_name} TO MOVE · Stockfish analysing...")
        self.best_move_label.configure(text="Calculating...")
        self.evaluation_label.configure(text="--")
        self.uci_label.configure(text="UCI: --")
        self.best_reason_label.configure(text="Evaluating the position and candidate plans...")
        self.last_move_label.configure(text="Opponent's last move: analysing...")
        self.threat_label.configure(text="Scanning for checks and direct threats...")
        for label in self.alternative_labels:
            label.configure(text="Calculating alternative moves...")
        self.depth_label.configure(text="Only your side's legal moves are being analysed.")
        self.has_analysis = False
        try:
            self._draw_move_preview(chess.Board(fen), None)
        except ValueError:
            pass

    def show_analysis(self, result):
        if self.closed:
            return
        expected_side = "White" if self.player_color == chess.WHITE else "Black"
        if result.get("player_side") != expected_side:
            return

        lines = result.get("lines", [])
        if not lines:
            self.set_game_over(result.get("status", "No legal move available"))
            return

        try:
            board = chess.Board(result["fen"])
            best_move = chess.Move.from_uci(lines[0]["uci"])
        except (KeyError, ValueError):
            self.set_status("Could not display the latest engine position")
            return

        if best_move not in board.legal_moves:
            self.set_status("Engine returned a move that is not legal in this position")
            return

        best = lines[0]
        self.best_move_label.configure(text=best["move"])
        self.evaluation_label.configure(text=best["evaluation"])
        self.uci_label.configure(text=f"{best['uci']} · {chess.square_name(best_move.from_square)} → {chess.square_name(best_move.to_square)}")
        self.best_reason_label.configure(
            text=describe_candidate_move(board, best_move, self.player_color)
        )
        self._draw_move_preview(board, best_move)

        last_move_text, threat_text = describe_opponent_threats(
            board,
            self.player_color,
            result.get("previous_fen"),
            result.get("last_move_san"),
        )
        self.last_move_label.configure(text=last_move_text)
        self.threat_label.configure(text=threat_text)

        for index, label in enumerate(self.alternative_labels, start=1):
            if index < len(lines):
                alternative = lines[index]
                try:
                    move = chess.Move.from_uci(alternative["uci"])
                    idea = describe_candidate_move(board, move, self.player_color)
                    comparison = explain_alternative(best, alternative)
                    text = (
                        f"{index + 1}. {alternative['move']}   {alternative['evaluation']}   "
                        f"Depth {alternative['depth']}\n"
                        f"Idea: {idea}\n"
                        f"Why it ranks lower: {comparison}"
                    )
                except (ValueError, KeyError):
                    text = f"{index + 1}. {alternative.get('move', '--')} · Explanation unavailable"
                label.configure(text=text)
            else:
                label.configure(text="No additional candidate returned by Stockfish.")

        side_name = "White" if self.player_color == chess.WHITE else "Black"
        self.depth_label.configure(
            text=f"Depth: {result.get('depth', '--')} · Evaluation from {side_name}'s perspective · Move highlighted below"
        )
        self.has_analysis = True
        if self.paused:
            self.set_status("PAUSED · Latest recommendations remain visible")
        else:
            self.set_status(f"{side_name.upper()} · BEST MOVES AND EXPLANATIONS")

    def pump(self):
        if self.closed:
            return
        try:
            self.root.update_idletasks()
            self.root.update()
        except tk.TclError:
            self.closed = True

    def close(self):
        self.closed = True
        try:
            self.root.destroy()
        except tk.TclError:
            pass

# ============================================================
# 7. LOAD YOLO MODEL
# ============================================================


def load_model():
    print("\nLoading chess recognition model...")
    weights = hf_hub_download(
        repo_id=MODEL_REPO,
        filename=MODEL_FILE,
    )
    model = YOLO(weights)

    available = set(model.names.values()) if isinstance(model.names, dict) else set(model.names)
    missing = set(PIECE_TYPES) - available
    if missing:
        raise RuntimeError(f"YOLO model is missing classes: {sorted(missing)}")

    print("YOLO model loaded successfully.")
    print("Model classes:", model.names)
    return model

# ============================================================
# 8. BOARD SELECTION AND TARGET CHROME WINDOW
# ============================================================


def select_chessboard(sct, monitor):
    print("\nSwitch to Chrome and open your Chess.com game.")
    for remaining in range(COUNTDOWN_SECONDS, 0, -1):
        print(f"Screenshot in {remaining} seconds...", flush=True)
        time.sleep(1)

    # Remember the actual Chrome window before OpenCV opens its ROI window.
    target_hwnd, target_title, target_class = get_foreground_info()
    if not target_hwnd:
        raise RuntimeError("Could not identify the foreground window.")

    is_chrome = (
        "chrome_widgetwin" in target_class.lower()
        or "google chrome" in target_title.lower()
    )
    if not is_chrome:
        raise RuntimeError(
            "Chrome was not active at capture time. Restart and switch to Chrome during the countdown."
        )

    title_lower = target_title.lower()
    site_keyword = None
    if "chess.com" in title_lower:
        site_keyword = "chess.com"
    elif "lichess" in title_lower:
        site_keyword = "lichess"

    print("\nTarget Chrome window:", target_title)
    if site_keyword:
        print("Tab checking enabled for:", site_keyword)
    else:
        print("Website name not found in title; exact-title tracking will be used.")

    screenshot = np.array(sct.grab(monitor))
    screenshot = cv2.cvtColor(screenshot, cv2.COLOR_BGRA2BGR)
    original_height, original_width = screenshot.shape[:2]

    scale = min(1.0, 1400 / original_width, 850 / original_height)
    preview_width = max(1, int(original_width * scale))
    preview_height = max(1, int(original_height * scale))
    preview = cv2.resize(screenshot, (preview_width, preview_height), interpolation=cv2.INTER_AREA)

    print("\nSelect ONLY the full 8x8 chessboard. Press ENTER to confirm or ESC to cancel.")
    x, y, w, h = cv2.selectROI("Select Chessboard", preview, False, False)
    cv2.destroyAllWindows()

    if w == 0 or h == 0:
        raise RuntimeError("Chessboard selection cancelled.")

    x1 = round(x * original_width / preview_width)
    y1 = round(y * original_height / preview_height)
    x2 = round((x + w) * original_width / preview_width)
    y2 = round((y + h) * original_height / preview_height)

    x1 = max(0, min(x1, original_width))
    y1 = max(0, min(y1, original_height))
    x2 = max(0, min(x2, original_width))
    y2 = max(0, min(y2, original_height))

    width = x2 - x1
    height = y2 - y1
    if width < 100 or height < 100:
        raise RuntimeError("Selected area is too small. Select the whole board.")
    if abs(width - height) / max(width, height) > 0.08:
        raise RuntimeError("Selected area is not square. Select the full chessboard only.")

    width -= width % 2
    height -= height % 2
    region = {
        "left": int(monitor["left"]) + x1,
        "top": int(monitor["top"]) + y1,
        "width": width,
        "height": height,
    }
    print("Chessboard selected:", width, "x", height)
    return region, target_hwnd, target_title, site_keyword

# ============================================================
# 9. YOLO BOARD RECOGNITION
# ============================================================


def board_to_types(position):
    matrix = []
    for rank in range(7, -1, -1):
        row = []
        for file_index in range(8):
            piece = position.piece_at(chess.square(file_index, rank))
            row.append(None if piece is None else piece.symbol().lower())
        matrix.append(tuple(row))
    return tuple(matrix)


def board_to_symbols(position):
    """Return an 8x8 matrix with exact FEN symbols (uppercase White, lowercase Black)."""
    matrix = []
    for rank in range(7, -1, -1):
        row = []
        for file_index in range(8):
            piece = position.piece_at(chess.square(file_index, rank))
            row.append(None if piece is None else piece.symbol())
        matrix.append(tuple(row))
    return tuple(matrix)


START_BOARD = chess.Board()
START_MATRIX = board_to_types(START_BOARD)


def _detection_square_from_box(box_xyxy):
    """Map a YOLO box to one square only when its size and centre are plausible."""
    x1, y1, x2, y2 = [float(value) for value in box_xyxy]
    box_width = x2 - x1
    box_height = y2 - y1
    cell = BOARD_SIZE / 8.0

    if box_width < MIN_PIECE_BOX_WIDTH or box_height < MIN_PIECE_BOX_HEIGHT:
        return None
    if box_width > cell * MAX_PIECE_BOX_FRACTION:
        return None
    if box_height > cell * MAX_PIECE_BOX_FRACTION:
        return None

    center_x = (x1 + x2) / 2.0
    center_y = (y1 + y2) / 2.0
    if not (0.0 <= center_x < BOARD_SIZE and 0.0 <= center_y < BOARD_SIZE):
        return None

    col = int(center_x / cell)
    row = int(center_y / cell)
    local_x = (center_x - col * cell) / cell
    local_y = (center_y - row * cell) / cell

    # A detection whose centre lies on a square boundary is often assigned
    # to the wrong cell, so discard it rather than inventing occupancy.
    if not (SQUARE_CENTER_MARGIN <= local_x <= 1.0 - SQUARE_CENTER_MARGIN):
        return None
    if not (SQUARE_CENTER_MARGIN <= local_y <= 1.0 - SQUARE_CENTER_MARGIN):
        return None

    return row, col


def _annotate_filtered_detections(image, selected_boxes):
    """Draw only detections that survived confidence and geometry filtering."""
    annotated = image.copy()
    for x1, y1, x2, y2, label, confidence in selected_boxes:
        p1 = (int(round(x1)), int(round(y1)))
        p2 = (int(round(x2)), int(round(y2)))
        cv2.rectangle(annotated, p1, p2, (40, 210, 120), 2)
        text = f"{label} {confidence:.2f}"
        text_y = max(14, p1[1] - 5)
        cv2.putText(
            annotated,
            text,
            (p1[0], text_y),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.42,
            (40, 210, 120),
            1,
            cv2.LINE_AA,
        )
    return annotated


def _run_piece_detector(image, model, rotate_override=None):
    """Run YOLO on the ORIGINAL on-screen board image.

    Critical Black-side fix:
    Never rotate the pixels before YOLO inference. On a flipped Chess.com
    board the piece sprites remain upright even though the square coordinates
    are rotated 180 degrees. Rotating the full image turns every piece upside
    down, which is out-of-distribution for the detector and caused false
    bishops / missed pieces in Black mode.

    The requested orientation is applied later to detected row/column
    coordinates only. This preserves upright piece artwork for YOLO while
    keeping the internal FEN in standard orientation.
    """
    resized = cv2.resize(
        image,
        (BOARD_SIZE, BOARD_SIZE),
        interpolation=cv2.INTER_LINEAR,
    )
    results = model.predict(
        source=resized,
        imgsz=BOARD_SIZE,
        conf=YOLO_CONFIDENCE,
        iou=0.45,
        max_det=64,
        verbose=False,
    )
    return resized, results[0]


def _canonical_square_from_screen(row, col, rotate_override=None):
    """Map screen grid coordinates to standard FEN coordinates.

    A 180-degree-flipped board maps screen (row, col) to
    canonical (7-row, 7-col). Piece pixels themselves are never rotated.
    """
    should_rotate = ROTATE_BOARD_180 if rotate_override is None else bool(rotate_override)
    if should_rotate:
        return 7 - row, 7 - col
    return row, col


def recognize_board(image, model, rotate_override=None):
    """Recognize piece types; filter weak and geometrically implausible boxes."""
    resized, result = _run_piece_detector(image, model, rotate_override)
    matrix = [[None] * 8 for _ in range(8)]
    scores = np.zeros((8, 8), dtype=np.float32)
    best_boxes = [[None] * 8 for _ in range(8)]
    detection_count = 0

    if result.boxes is not None:
        for box in result.boxes:
            class_id = int(box.cls[0].item())
            confidence = float(box.conf[0].item())
            class_name = model.names[class_id]
            piece_type = PIECE_TYPES.get(class_name)
            if piece_type is None:
                continue

            square = _detection_square_from_box(box.xyxy[0].tolist())
            if square is None:
                continue

            screen_row, screen_col = square
            row, col = _canonical_square_from_screen(
                screen_row, screen_col, rotate_override
            )
            detection_count += 1
            if confidence > scores[row, col]:
                matrix[row][col] = piece_type
                scores[row, col] = confidence
                best_boxes[row][col] = (
                    *[float(value) for value in box.xyxy[0].tolist()],
                    class_name,
                    confidence,
                )

    selected_boxes = [
        best_boxes[row][col]
        for row in range(8)
        for col in range(8)
        if best_boxes[row][col] is not None
    ]
    annotated = _annotate_filtered_detections(resized, selected_boxes)

    return (
        tuple(tuple(row) for row in matrix),
        scores,
        annotated,
        detection_count,
    )


def recognize_coloured_board(image, model, rotate_override=None):
    """Recognize exact white/black symbols for manual board resynchronization."""
    resized, result = _run_piece_detector(image, model, rotate_override)
    matrix = [[None] * 8 for _ in range(8)]
    scores = np.zeros((8, 8), dtype=np.float32)
    best_boxes = [[None] * 8 for _ in range(8)]
    detections = 0

    if result.boxes is not None:
        for box in result.boxes:
            class_id = int(box.cls[0].item())
            confidence = float(box.conf[0].item())
            class_name = model.names[class_id]
            symbol = PIECE_SYMBOLS.get(class_name)
            if symbol is None:
                continue

            square = _detection_square_from_box(box.xyxy[0].tolist())
            if square is None:
                continue

            screen_row, screen_col = square
            row, col = _canonical_square_from_screen(
                screen_row, screen_col, rotate_override
            )
            detections += 1
            if confidence > scores[row, col]:
                matrix[row][col] = symbol
                scores[row, col] = confidence
                best_boxes[row][col] = (
                    *[float(value) for value in box.xyxy[0].tolist()],
                    class_name,
                    confidence,
                )

    selected_boxes = [
        best_boxes[row][col]
        for row in range(8)
        for col in range(8)
        if best_boxes[row][col] is not None
    ]
    annotated = _annotate_filtered_detections(resized, selected_boxes)
    return tuple(tuple(row) for row in matrix), scores, annotated, detections


def _standard_start_symbol_matrix():
    """Return the exact coloured 8x8 matrix for the standard initial position."""
    start_board = chess.Board()
    rows = []
    for rank in range(7, -1, -1):
        row = []
        for file_index in range(8):
            piece = start_board.piece_at(chess.square(file_index, rank))
            row.append(None if piece is None else piece.symbol())
        rows.append(tuple(row))
    return tuple(rows)


START_SYMBOL_MATRIX = _standard_start_symbol_matrix()


def _score_colour_orientation(samples):
    """Score an orientation from piece colours and their relative board halves.

    This works on mid-game positions too; unlike the old calibration it does
    not compare a mid-game board against the untouched starting position.
    Canonical FEN orientation has White toward the bottom and Black toward the top.
    """
    total_score = 0.0
    total_weight = 0.0
    detections = 0
    min_votes = max(2, int(np.ceil(len(samples) * 0.60)))

    for row in range(8):
        for col in range(8):
            votes = {}
            for sample in samples:
                symbol = sample["matrix"][row][col]
                confidence = float(sample["scores"][row, col])
                if symbol is not None and confidence >= YOLO_CONFIDENCE:
                    votes.setdefault(symbol, []).append(confidence)

            if not votes:
                continue

            ranked = sorted(
                votes.items(),
                key=lambda item: (len(item[1]), sum(item[1]) / len(item[1])),
                reverse=True,
            )
            symbol, values = ranked[0]
            if len(values) < min_votes:
                continue
            if len(ranked) > 1 and len(values) == len(ranked[1][1]):
                continue

            confidence = float(sum(values) / len(values))
            # Ignore pieces in the two central ranks for orientation evidence;
            # their location is not a reliable indicator of board perspective.
            vertical_distance = abs(row - 3.5) / 3.5
            if vertical_distance < 0.42:
                continue

            # Uppercase = White; lowercase = Black.
            white_piece = symbol.isupper()
            on_expected_half = (
                (white_piece and row >= 4)
                or ((not white_piece) and row <= 3)
            )
            weight = confidence * vertical_distance
            total_weight += weight
            total_score += weight if on_expected_half else -weight
            detections += 1

    normalized = total_score / total_weight if total_weight else 0.0
    return {
        "score": total_score,
        "normalized": normalized,
        "detections": detections,
    }


def calibrate_board_orientation(
    sct, region, model, configured_rotation,
    target_hwnd, site_keyword, target_title, panel=None,
):
    """Detect whether a 180-degree normalization is needed from piece colours.

    Captures both possible orientations over several frames. If Chrome is not
    foreground, it asks the user to return to the target tab and waits instead
    of sampling the VS Code screen. Weak evidence falls back to the user's
    explicit setup choice.
    """
    print("\nChecking board orientation from detected piece colours...")
    if panel is not None:
        panel.set_status("CHECKING BOARD ORIENTATION · Reading piece colours")
        panel.pump()

    wait_deadline = time.perf_counter() + 30.0
    if not is_target_chrome_active(target_hwnd, site_keyword, target_title):
        print("Click the selected Chess.com Chrome window to continue orientation detection.")

    while (
        not is_target_chrome_active(target_hwnd, site_keyword, target_title)
        and time.perf_counter() < wait_deadline
        and not stop_event.is_set()
    ):
        time.sleep(0.15)

    if stop_event.is_set():
        raise RuntimeError("Analyzer stopped during orientation calibration.")

    if not is_target_chrome_active(target_hwnd, site_keyword, target_title):
        print(
            "Chrome did not become active in time. Falling back to the setup orientation: "
            + ("Black at bottom" if configured_rotation else "White at bottom")
        )
        return configured_rotation

    samples_by_rotation = {False: [], True: []}
    sample_index = 0
    while sample_index < ORIENTATION_CALIBRATION_FRAMES:
        if stop_event.is_set():
            raise RuntimeError("Analyzer stopped during orientation calibration.")

        if not is_target_chrome_active(target_hwnd, site_keyword, target_title):
            print("Chrome became inactive; waiting before continuing orientation detection...")
            while (
                not is_target_chrome_active(target_hwnd, site_keyword, target_title)
                and not stop_event.is_set()
            ):
                time.sleep(0.15)
            if stop_event.is_set():
                raise RuntimeError("Analyzer stopped during orientation calibration.")
            # Discard partial samples after an interruption so the sample sets
            # for both orientations always contain the same visible position.
            samples_by_rotation = {False: [], True: []}
            sample_index = 0
            continue

        frame = np.asarray(sct.grab(region))
        frame = cv2.cvtColor(frame, cv2.COLOR_BGRA2BGR)

        # Detect upright screen pixels once. The alternate orientation is a
        # 180-degree flip of the detected 8x8 grid, not a rotated image inference.
        matrix, scores, _annotated, _count = recognize_coloured_board(
            frame, model, rotate_override=False
        )
        rotated_matrix = tuple(
            tuple(reversed(row)) for row in reversed(matrix)
        )
        rotated_scores = np.flip(scores, axis=(0, 1)).copy()

        samples_by_rotation[False].append({
            "matrix": matrix,
            "scores": scores,
        })
        samples_by_rotation[True].append({
            "matrix": rotated_matrix,
            "scores": rotated_scores,
        })

        sample_index += 1
        if sample_index < ORIENTATION_CALIBRATION_FRAMES:
            time.sleep(ORIENTATION_CALIBRATION_DELAY)

    metrics = {
        rotation: _score_colour_orientation(samples)
        for rotation, samples in samples_by_rotation.items()
    }

    no_rotation = metrics[False]
    rotated = metrics[True]
    print("Orientation evidence (no rotation):", no_rotation)
    print("Orientation evidence (180-degree rotation):", rotated)

    best_rotation = max(
        (False, True),
        key=lambda rotation: metrics[rotation]["normalized"],
    )
    best = metrics[best_rotation]
    other = metrics[not best_rotation]
    margin = best["normalized"] - other["normalized"]

    convincing = (
        best["detections"] >= 6
        and best["normalized"] >= 0.16
        and margin >= 0.28
    )

    if convincing:
        description = "Black at bottom / rotate 180 degrees" if best_rotation else "White at bottom / no rotation"
        print("Board orientation detected automatically:", description)
        return best_rotation

    print(
        "Orientation evidence is inconclusive. Using the board orientation "
        "selected in the setup window:",
        "Black at bottom" if configured_rotation else "White at bottom",
    )
    return configured_rotation

def aggregate_live_observations(samples):
    """Apply per-square temporal voting and count empty frames explicitly.

    A transient false positive seen in only one or two of five frames cannot
    occupy a square. Four-of-five detections are normally required; three-of-
    five is accepted only when confidence is high and empty observations lose.
    Close conflicts between different piece types remain empty/uncertain.
    """
    sample_total = len(samples)
    if sample_total < LIVE_FRAME_WINDOW:
        raise ValueError("Not enough frames for live board consensus.")

    voted = [[None] * 8 for _ in range(8)]
    confidence = np.zeros((8, 8), dtype=np.float32)
    uncertain = []

    for row in range(8):
        for col in range(8):
            observations = {}
            empty_votes = 0

            for sample in samples:
                symbol = sample["matrix"][row][col]
                score = float(sample["scores"][row, col])
                if symbol is None:
                    empty_votes += 1
                else:
                    observations.setdefault(symbol, []).append(score)

            if not observations:
                continue

            ranked = sorted(
                observations.items(),
                key=lambda item: (len(item[1]), sum(item[1]) / len(item[1])),
                reverse=True,
            )
            best_symbol, best_values = ranked[0]
            best_votes = len(best_values)
            average_score = sum(best_values) / best_votes

            if len(ranked) > 1:
                second_votes = len(ranked[1][1])
                if best_votes - second_votes < LIVE_CONFLICT_VOTE_MARGIN:
                    uncertain.append(chess.square_name(chess.square(col, 7 - row)))
                    continue

            enough_votes = (
                best_votes >= LIVE_MIN_PIECE_VOTES
                or (
                    best_votes >= LIVE_HIGH_CONFIDENCE_VOTES
                    and average_score >= LIVE_HIGH_CONFIDENCE_THRESHOLD
                )
            )
            if not enough_votes or average_score < LIVE_MIN_AVERAGE_CONFIDENCE:
                if empty_votes < best_votes:
                    uncertain.append(chess.square_name(chess.square(col, 7 - row)))
                continue

            # A piece must be observed more often than the square is observed empty.
            if best_votes <= empty_votes:
                uncertain.append(chess.square_name(chess.square(col, 7 - row)))
                continue

            voted[row][col] = best_symbol
            confidence[row, col] = average_score

    return tuple(tuple(row) for row in voted), confidence, uncertain

def _collect_refresh_samples(
    sct, region, model, target_hwnd, site_keyword, target_title,
    panel, existing_samples, additional_count, total_target
):
    """Capture extra board frames for a manual refresh retry."""
    for _ in range(additional_count):
        if not is_target_chrome_active(target_hwnd, site_keyword, target_title):
            raise RuntimeError(
                "Chrome became inactive during refresh. Return to the chessboard "
                "and press Refresh again."
            )

        frame = np.asarray(sct.grab(region))
        frame = cv2.cvtColor(frame, cv2.COLOR_BGRA2BGR)
        coloured_matrix, confidence_grid, annotated, detection_count = (
            recognize_coloured_board(frame, model)
        )

        existing_samples.append({
            "matrix": coloured_matrix,
            "scores": confidence_grid,
            "frame": frame,
            "annotated": annotated,
            "detections": detection_count,
        })

        if panel is not None:
            panel.set_status(
                f"REFRESHING BOARD · {len(existing_samples)}/{total_target} samples"
            )
            panel.pump()

        time.sleep(REFRESH_SAMPLE_DELAY)

    return existing_samples


def _vote_refresh_matrix(samples, previous_position=None):
    """Build a per-square consensus, including colour-conflict handling.

    A piece must be detected repeatedly across the sample set. When the
    recognizer alternates only the colour of a piece on a square that still
    contains the same piece type in the previous tracked position, the known
    colour is used as a tie-breaker. Otherwise ambiguous squares remain
    unresolved and trigger another sampling batch instead of guessing.
    """
    sample_total = len(samples)
    min_votes = max(
        REFRESH_MIN_ABSOLUTE_VOTES,
        int(np.ceil(sample_total * REFRESH_MIN_VOTE_RATIO)),
    )

    voted = [[None] * 8 for _ in range(8)]
    vote_confidence = np.zeros((8, 8), dtype=np.float32)
    unresolved = []

    for row in range(8):
        for col in range(8):
            observations = {}

            for sample in samples:
                symbol = sample["matrix"][row][col]
                confidence = float(sample["scores"][row, col])
                if symbol is None:
                    continue

                entry = observations.setdefault(symbol, [])
                entry.append(confidence)

            if not observations:
                continue

            ranked = sorted(
                observations.items(),
                key=lambda item: (
                    sum(value * value for value in item[1]),
                    len(item[1]),
                    sum(item[1]) / len(item[1]),
                ),
                reverse=True,
            )

            best_symbol, best_values = ranked[0]
            best_votes = len(best_values)
            best_average = sum(best_values) / best_votes
            empty_votes = sample_total - sum(len(values) for values in observations.values())

            # A previous known piece can settle colour-only YOLO flips at
            # a square, but only if that exact symbol was actually detected.
            if previous_position is not None:
                square = chess.square(col, 7 - row)
                old_piece = previous_position.piece_at(square)
                if old_piece is not None:
                    old_symbol = old_piece.symbol()
                    old_values = observations.get(old_symbol, [])
                    if (
                        old_values
                        and old_symbol.lower() == best_symbol.lower()
                        and len(old_values) >= best_votes - 1
                        and best_votes - len(old_values) <= 1
                    ):
                        best_symbol = old_symbol
                        best_values = old_values
                        best_votes = len(old_values)
                        best_average = sum(best_values) / best_votes

            if best_votes < min_votes:
                unresolved.append(chess.square_name(chess.square(col, 7 - row)))
                continue

            if best_average < REFRESH_MIN_AVERAGE_CONFIDENCE:
                unresolved.append(chess.square_name(chess.square(col, 7 - row)))
                continue

            # Require more positive observations than empty observations.
            if best_votes <= empty_votes:
                unresolved.append(chess.square_name(chess.square(col, 7 - row)))
                continue

            if len(ranked) > 1:
                second_symbol, second_values = ranked[1]
                second_votes = len(second_values)

                # Do not accept near-ties between different piece types.
                # Colour-only ties can be resolved by the previous board above.
                if (
                    second_symbol.lower() != best_symbol.lower()
                    and best_votes - second_votes <= 1
                ):
                    unresolved.append(chess.square_name(chess.square(col, 7 - row)))
                    continue

            voted[row][col] = best_symbol
            vote_confidence[row, col] = best_average

    return tuple(tuple(row) for row in voted), vote_confidence, unresolved


def _build_valid_refresh_position(voted, previous_position, player_color):
    """Convert voted symbols to a valid board and infer a safe side-to-move.

    The preferred state is the player's turn (the normal refresh point after
    the opponent has moved). If that assignment is invalid specifically
    because the opposite king is in check, test the other turn as a fallback.
    """
    base = chess.Board(None)

    for row in range(8):
        rank = 7 - row
        for col in range(8):
            symbol = voted[row][col]
            if symbol is not None:
                base.set_piece_at(
                    chess.square(col, rank),
                    chess.Piece.from_symbol(symbol),
                )

    base.ep_square = None
    base.halfmove_clock = 0
    base.fullmove_number = (
        max(1, previous_position.fullmove_number)
        if previous_position is not None else 1
    )

    if previous_position is not None:
        base.castling_rights = previous_position.castling_rights
        base.castling_rights = base.clean_castling_rights()
    else:
        base.castling_rights = chess.BB_EMPTY

    white_kings = len(base.pieces(chess.KING, chess.WHITE))
    black_kings = len(base.pieces(chess.KING, chess.BLACK))
    if white_kings != 1 or black_kings != 1:
        raise RuntimeError(
            f"Piece scan found {white_kings} white king(s) and "
            f"{black_kings} black king(s). More samples are needed."
        )

    back_rank_pawns = (
        base.pieces(chess.PAWN, chess.WHITE)
        & (chess.BB_RANK_1 | chess.BB_RANK_8)
    ) | (
        base.pieces(chess.PAWN, chess.BLACK)
        & (chess.BB_RANK_1 | chess.BB_RANK_8)
    )
    if back_rank_pawns:
        raise RuntimeError(
            "Piece scan placed a pawn on rank 1 or 8. "
            "More samples are needed."
        )

    # Check both possible turns. Prefer the configured player's turn, but
    # recover automatically if only the opponent-to-move version is valid.
    valid_candidates = []
    statuses = {}

    for turn in (player_color, not player_color):
        candidate = base.copy(stack=False)
        candidate.turn = turn
        status = candidate.status()
        statuses[turn] = status
        if candidate.is_valid():
            valid_candidates.append(candidate)

    if not valid_candidates:
        preferred_status = statuses.get(player_color)
        other_status = statuses.get(not player_color)
        raise RuntimeError(
            "Detected pieces do not form a valid chess position. "
            f"Validation statuses: preferred={preferred_status}, other={other_status}. "
            "More samples are needed."
        )

    # In the normal recovery workflow the player is to move after the
    # opponent's move. If both are valid, retain that intended behaviour.
    for candidate in valid_candidates:
        if candidate.turn == player_color:
            return candidate

    print(
        "Refresh note: the board is only valid with the opponent to move; "
        "using that turn so the game state is not rejected."
    )
    return valid_candidates[0]


def build_resynchronized_board(
    sct, region, model, previous_position, player_color,
    target_hwnd, site_keyword, target_title, panel
):
    """Robustly re-scan the board, retrying with more frames before failing.

    The old implementation used only five frames and required a piece to be
    detected in at least three of them. One missed or miscoloured detection
    could therefore produce a missing king/piece or invalid position. This
    version settles the board first, samples up to 21 frames in batches, uses
    confidence-weighted per-square voting, and retries validation automatically.
    """
    samples = []
    total_raw_counts = []
    last_validation_error = None
    last_position = None

    # Let any move animation, premove animation, or transition finish before
    # collecting the first frame batch.
    if panel is not None:
        panel.set_status("REFRESH · Waiting for board animation to settle...")
        panel.pump()
    time.sleep(REFRESH_INITIAL_SETTLE_SECONDS)

    batch_sizes = [
        REFRESH_SAMPLE_COUNT,
        REFRESH_RETRY_BATCH_SIZE,
        REFRESH_RETRY_BATCH_SIZE,
    ]

    for batch_index, batch_size in enumerate(batch_sizes, start=1):
        if len(samples) >= REFRESH_MAX_SAMPLES:
            break

        batch_size = min(batch_size, REFRESH_MAX_SAMPLES - len(samples))
        if batch_size <= 0:
            break

        if panel is not None:
            panel.set_status(
                f"REFRESH · Scanning board (batch {batch_index})..."
            )
            panel.pump()

        _collect_refresh_samples(
            sct, region, model, target_hwnd, site_keyword, target_title,
            panel, samples, batch_size, REFRESH_MAX_SAMPLES
        )
        total_raw_counts = [sample["detections"] for sample in samples]

        voted, vote_confidence, unresolved = _vote_refresh_matrix(
            samples, previous_position
        )

        try:
            refreshed = _build_valid_refresh_position(
                voted, previous_position, player_color
            )

            # A valid board must also be based on a reasonably complete scan.
            # The board validity test catches kings/check/pawn constraints;
            # this check catches a scan that silently missed many pieces.
            detected_pieces = sum(
                symbol is not None for row in voted for symbol in row
            )
            if detected_pieces < 4:
                raise RuntimeError(
                    f"Only {detected_pieces} pieces were recognized. "
                    "Check the crop and retry."
                )

            last_position = refreshed
            break

        except Exception as exc:
            last_validation_error = str(exc)
            print(
                f"Refresh batch {batch_index} did not validate: "
                f"{last_validation_error}"
            )
            if unresolved:
                print(
                    "Uncertain squares:",
                    ", ".join(unresolved[:16]),
                    "..." if len(unresolved) > 16 else ""
                )

            # Automatically continue to a larger sample set instead of
            # making the user move a piece just to change the image.
            if len(samples) < REFRESH_MAX_SAMPLES:
                if panel is not None:
                    panel.set_status(
                        f"REFRESH · Detection uncertain; retrying with more frames "
                        f"({len(samples)}/{REFRESH_MAX_SAMPLES})"
                    )
                    panel.pump()
                continue

    if last_position is None:
        raise RuntimeError(
            f"Refresh could not confidently reconstruct the board after "
            f"{len(samples)} frames. Last issue: {last_validation_error or 'unknown'}. "
            "Keep the board still, ensure the full 8x8 board is selected, and try again."
        )

    cv2.imwrite(str(BOARD_IMAGE_FILE), samples[-1]["frame"])
    cv2.imwrite(str(DETECTION_IMAGE_FILE), samples[-1]["annotated"])

    print("\nRefresh detections per sample:", total_raw_counts)
    print("Accepted board after", len(samples), "frames:")
    print(last_position)
    print(
        "Refresh side to move:",
        "White" if last_position.turn == chess.WHITE else "Black"
    )
    print("Recovered FEN:", last_position.fen(en_passant="fen"))

    return last_position


# ============================================================
# 10. START POSITION AND LEGAL MOVE MATCHING
# ============================================================


def _score_coloured_position_match(expected_board, observed_symbols, confidence_grid):
    """Score a detected coloured matrix against one candidate legal position."""
    expected = board_to_symbols(expected_board)
    exact = 0
    missing = 0
    extras = 0
    wrong_type = 0
    wrong_colour = 0

    for row in range(8):
        for col in range(8):
            exp = expected[row][col]
            actual = observed_symbols[row][col]
            confidence = float(confidence_grid[row, col])

            if exp is None:
                if actual is not None and confidence >= 0.48:
                    extras += 1
                continue

            if actual is None:
                missing += 1
            elif actual == exp:
                exact += 1
            elif actual.lower() == exp.lower():
                wrong_colour += 1
            elif confidence >= 0.48:
                wrong_type += 1
            else:
                missing += 1

    score = (
        exact
        - 1.7 * missing
        - 3.0 * extras
        - 4.0 * wrong_type
        - 2.2 * wrong_colour
    )

    return {
        "score": score,
        "exact": exact,
        "missing": missing,
        "extras": extras,
        "wrong_type": wrong_type,
        "wrong_colour": wrong_colour,
    }


def is_starting_position(observed, coloured_observed=None, coloured_confidence=None):
    """Only initialize from the initial position when colour-aware evidence agrees."""
    if coloured_observed is None or coloured_confidence is None:
        return False

    match = _score_coloured_position_match(
        chess.Board(), coloured_observed, coloured_confidence
    )
    return (
        match["exact"] >= 28
        and match["missing"] == 0
        and match["extras"] <= 5
        and match["wrong_type"] <= 3
        and match["wrong_colour"] <= 4
    )


def bootstrap_position_from_opening(
    observed_symbols, confidence_grid, max_plies=2
):
    """Infer a unique early opening position from a coloured board scan.

    Uses ranked legal-position matching rather than brittle exact thresholds.
    This specifically supports starting Black's analyzer after White has made
    the first move (for example 1.e4), even if YOLO misses or flips a few
    detections. It never accepts a weak or ambiguous match.
    """
    start_board = chess.Board()

    for depth in range(1, max_plies + 1):
        working = start_board.copy(stack=True)
        path = []
        candidates = []

        def search(remaining):
            if remaining == 0:
                metrics = _score_coloured_position_match(
                    working, observed_symbols, confidence_grid
                )
                detected_count = sum(
                    1
                    for row in observed_symbols
                    for symbol in row
                    if symbol is not None
                )
                plausible = (
                    detected_count >= 22
                    and metrics["exact"] >= 21
                    and metrics["missing"] <= 9
                    and metrics["extras"] <= 7
                    and metrics["wrong_type"] <= 4
                    and metrics["wrong_colour"] <= 6
                )
                if plausible:
                    quality = (
                        metrics["exact"]
                        - 1.7 * metrics["missing"]
                        - 2.8 * metrics["extras"]
                        - 3.2 * metrics["wrong_type"]
                        - 2.4 * metrics["wrong_colour"]
                    )
                    candidates.append({
                        "quality": quality,
                        "metrics": metrics,
                        "board": working.copy(stack=True),
                        "moves": tuple(path),
                    })
                return

            for move in list(working.legal_moves):
                working.push(move)
                path.append(move)
                search(remaining - 1)
                path.pop()
                working.pop()

        search(depth)

        if not candidates:
            continue

        candidates.sort(key=lambda item: item["quality"], reverse=True)
        best = candidates[0]
        second_quality = candidates[1]["quality"] if len(candidates) > 1 else float("-inf")
        margin = best["quality"] - second_quality

        # A lone candidate is accepted. Multiple candidates require a clear
        # quality gap so an uncertain board is not assigned the wrong opening.
        if len(candidates) == 1 or margin >= 3.5:
            print(
                f"Opening bootstrap matched {depth} ply position "
                f"(score {best['quality']:.1f}, margin "
                f"{'n/a' if len(candidates) == 1 else f'{margin:.1f}'})."
            )
            return best["board"], False

        print(
            f"Opening bootstrap is ambiguous at {depth} plies: "
            f"{len(candidates)} plausible positions; best margin {margin:.1f}."
        )
        return None, True

    return None, False


def is_starting_position_types(observed_types, confidence_grid):
    """Recognize the standard initial layout even if YOLO confuses piece colours.

    Piece-type positions are colour-independent in the initial layout. The
    orientation is already normalized to canonical square coordinates before
    this function is called. This is a guarded fallback for Black startup.
    """
    exact = 0
    missing = 0
    extras = 0
    wrong = 0

    for row in range(8):
        for col in range(8):
            expected = START_MATRIX[row][col]
            actual = observed_types[row][col]
            confidence = float(confidence_grid[row, col])

            if expected is None:
                if actual is not None and confidence >= 0.48:
                    extras += 1
            elif actual is None:
                missing += 1
            elif actual == expected:
                exact += 1
            elif confidence >= 0.48:
                wrong += 1
            else:
                missing += 1

    return (
        exact >= 28
        and missing == 0
        and extras <= 5
        and wrong <= 3
    )


def bootstrap_position_from_opening_types(observed_types, confidence_grid, max_plies=2):
    """Infer a standard opening position using piece types, not YOLO colours.

    This fallback is especially useful for a Black-side startup when the model
    recognises a White piece as its Black class (or vice versa). Legal move
    generation supplies the colours and turns; YOLO only needs to identify
    piece type and square. It still requires a clear best candidate margin.
    """
    start = chess.Board()

    def score_candidate(candidate):
        expected = board_to_types(candidate)
        exact = missing = extras = wrong = 0
        detected = 0

        for row in range(8):
            for col in range(8):
                exp = expected[row][col]
                actual = observed_types[row][col]
                conf = float(confidence_grid[row, col])
                if actual is not None:
                    detected += 1

                if exp is None:
                    if actual is not None and conf >= 0.48:
                        extras += 1
                elif actual is None:
                    missing += 1
                elif actual == exp:
                    exact += 1
                elif conf >= 0.48:
                    wrong += 1
                else:
                    missing += 1

        plausible = (
            detected >= 22
            and exact >= 21
            and missing <= 9
            and extras <= 7
            and wrong <= 4
        )
        quality = exact - 1.7 * missing - 2.8 * extras - 3.2 * wrong
        return plausible, quality, {
            "exact": exact,
            "missing": missing,
            "extras": extras,
            "wrong": wrong,
        }

    for depth in range(1, max_plies + 1):
        working = start.copy(stack=True)
        path = []
        candidates = []

        def search(remaining):
            if remaining == 0:
                plausible, quality, metrics = score_candidate(working)
                if plausible:
                    candidates.append({
                        "quality": quality,
                        "metrics": metrics,
                        "board": working.copy(stack=True),
                        "moves": tuple(path),
                    })
                return

            for move in list(working.legal_moves):
                working.push(move)
                path.append(move)
                search(remaining - 1)
                path.pop()
                working.pop()

        search(depth)
        if not candidates:
            continue

        candidates.sort(key=lambda item: item["quality"], reverse=True)
        best = candidates[0]
        second = candidates[1]["quality"] if len(candidates) > 1 else float("-inf")
        margin = best["quality"] - second

        if len(candidates) == 1 or margin >= 4.0:
            print(
                f"Piece-type opening bootstrap matched {depth} ply position "
                f"(score {best['quality']:.1f}, margin "
                f"{'n/a' if len(candidates) == 1 else f'{margin:.1f}'})."
            )
            return best["board"], False

        print(
            f"Piece-type opening bootstrap is ambiguous at {depth} plies "
            f"({len(candidates)} candidates, margin {margin:.1f})."
        )
        return None, True

    return None, False


def looks_like_initial_or_early_opening(observed_symbols, confidence_grid):
    """Avoid treating a noisy starting/first-move board as an arbitrary midgame.

    If most pieces still occupy their original squares and only a few pieces
    are off those squares, wait for a better opening match instead of forcing
    the selected player's turn onto a possibly incomplete initial position.
    """
    exact_home = 0
    off_home = 0
    confident_home_conflicts = 0

    for row in range(8):
        for col in range(8):
            expected = START_SYMBOL_MATRIX[row][col]
            actual = observed_symbols[row][col]
            confidence = float(confidence_grid[row, col])

            if expected is not None:
                if actual == expected and confidence >= YOLO_CONFIDENCE:
                    exact_home += 1
                elif actual is not None and confidence >= 0.48:
                    confident_home_conflicts += 1
            elif actual is not None and confidence >= 0.48:
                off_home += 1

    return (
        exact_home >= 22
        and off_home <= 8
        and confident_home_conflicts <= 6
    )


def build_position_from_detected_midgame(
    observed_symbols, confidence_grid, player_color, previous_position=None
):
    """Build a valid mid-game position when capture starts after the opening.

    A screenshot cannot recover move history, en-passant history, or prove
    castling rights. For a fresh mid-game sync, use no castling/en-passant
    rights (safe rather than inventing them) and assume the selected player's
    turn, which is the intended workflow: start after the opponent has moved.
    The caller can still use REFRESH BOARD later to resynchronize.
    """
    candidate = chess.Board(None)
    detected_count = 0
    confidence_values = []

    for row in range(8):
        rank = 7 - row
        for col in range(8):
            symbol = observed_symbols[row][col]
            confidence = float(confidence_grid[row, col])
            if symbol is None:
                continue
            if confidence < MIN_CHANGED_SQUARE_CONFIDENCE:
                continue
            candidate.set_piece_at(
                chess.square(col, rank),
                chess.Piece.from_symbol(symbol),
            )
            detected_count += 1
            confidence_values.append(confidence)

    if detected_count < 6:
        raise RuntimeError(
            f"Only {detected_count} confident pieces were recognized; "
            "not enough to initialize a reliable mid-game position."
        )

    if len(candidate.pieces(chess.KING, chess.WHITE)) != 1:
        raise RuntimeError("Mid-game scan did not identify exactly one White king.")
    if len(candidate.pieces(chess.KING, chess.BLACK)) != 1:
        raise RuntimeError("Mid-game scan did not identify exactly one Black king.")

    back_rank_pawns = (
        candidate.pieces(chess.PAWN, chess.WHITE)
        & (chess.BB_RANK_1 | chess.BB_RANK_8)
    ) | (
        candidate.pieces(chess.PAWN, chess.BLACK)
        & (chess.BB_RANK_1 | chess.BB_RANK_8)
    )
    if back_rank_pawns:
        raise RuntimeError("Mid-game scan placed a pawn on rank 1 or rank 8.")

    # Avoid impossible material counts caused by false-positive boxes.
    if len(candidate.pieces(chess.PAWN, chess.WHITE)) > 8:
        raise RuntimeError("Too many White pawns detected; rescan the board.")
    if len(candidate.pieces(chess.PAWN, chess.BLACK)) > 8:
        raise RuntimeError("Too many Black pawns detected; rescan the board.")

    candidate.turn = player_color
    candidate.ep_square = None
    candidate.halfmove_clock = 0
    candidate.fullmove_number = (
        max(1, previous_position.fullmove_number)
        if previous_position is not None else 1
    )

    if previous_position is not None:
        candidate.castling_rights = previous_position.clean_castling_rights()
    else:
        # Unknown game history: never invent castling rights from piece placement.
        candidate.castling_rights = chess.BB_EMPTY

    if not candidate.is_valid():
        # If the opponent is actually still to move, the alternate turn can
        # be valid. Preserve that state; Stockfish will wait for user's turn.
        alternate = candidate.copy(stack=False)
        alternate.turn = not player_color
        if alternate.is_valid():
            candidate = alternate
        else:
            raise RuntimeError(
                f"Detected mid-game position is not a valid chess position "
                f"(status {candidate.status()}). Try Refresh Board with the board still."
            )

    print(
        f"Mid-game board initialized from {detected_count} confident pieces; "
        f"average confidence {float(np.mean(confidence_values)):.2f}."
    )
    print(
        "Recovered side to move:",
        "White" if candidate.turn == chess.WHITE else "Black"
    )
    print(
        "NOTE: Castling/en-passant history cannot be recovered from a screenshot; "
        "castling rights were cleared for this initial sync."
    )
    return candidate

def _castling_square_groups(before, move_sequence):
    """Return the king/rook destination squares for each castle in a path.

    The project uses normal (non-Chess960) chess. For kingside castling the
    rook finishes on f1/f8; for queenside castling it finishes on d1/d8.
    """
    working = before.copy(stack=False)
    groups = []
    origins = set()

    for move in move_sequence:
        if working.is_castling(move):
            rank = chess.square_rank(move.from_square)
            kingside = (
                chess.square_file(move.to_square)
                > chess.square_file(move.from_square)
            )
            rook_from = chess.square(7 if kingside else 0, rank)
            rook_to = chess.square(5 if kingside else 3, rank)

            origins.add(move.from_square)
            origins.add(rook_from)
            groups.append({move.to_square, rook_to})

        working.push(move)

    return origins, groups


def transition_score(before, after, observed, confidence_grid, move_sequence=()):
    """Score a detected board against a legal transition.

    Normal moves remain strict. Castling gets a narrowly-scoped tolerance:
    its two origin squares must be empty (or have only a very weak transient
    detection), and at least one of the king/rook destination squares must be
    confidently recognized. One uncertain square per castle is tolerated.
    This handles a single missed rook/king detection without accepting an
    arbitrary illegal board.
    """
    changed_squares = [
        square for square in chess.SQUARES
        if before.piece_at(square) != after.piece_at(square)
    ]
    if len(changed_squares) < 2:
        return None

    # Unchanged squares are not evidence of the move. A repeated detector
    # hallucination (for example a bishop on an empty square) must not block an
    # otherwise clear legal move. Allow a bounded number of unchanged-square
    # artifacts; the actual changed squares below remain strict.
    changed_set = set(changed_squares)
    soft_false_positives = 0
    stable_artifacts = 0
    for square in chess.SQUARES:
        if square in changed_set:
            continue
        row = 7 - chess.square_rank(square)
        col = chess.square_file(square)
        expected_piece = after.piece_at(square)
        actual_piece = observed[row][col]
        confidence = float(confidence_grid[row, col])

        mismatch = False
        if expected_piece is None and actual_piece is not None:
            mismatch = True
        elif expected_piece is not None and actual_piece is not None:
            expected_type = expected_piece.symbol().lower()
            mismatch = actual_piece != expected_type

        if mismatch:
            if confidence >= UNEXPECTED_OCCUPIED_SOFT_CONFIDENCE:
                stable_artifacts += 1
            else:
                soft_false_positives += 1

        if stable_artifacts > MAX_UNCHANGED_STABLE_ARTIFACTS:
            return None
        if soft_false_positives > MAX_UNCHANGED_SOFT_FALSE_POSITIVES:
            return None

    castle_origins, castle_destination_groups = _castling_square_groups(
        before, move_sequence
    )
    castle_destinations = set().union(*castle_destination_groups) if castle_destination_groups else set()

    score = 0.0
    uncertain_castle_squares = 0
    confirmed_castle_destinations = set()

    for square in changed_squares:
        row = 7 - chess.square_rank(square)
        col = chess.square_file(square)
        expected_piece = after.piece_at(square)
        actual_piece = observed[row][col]
        confidence = float(confidence_grid[row, col])

        if expected_piece is None:
            if actual_piece is None:
                score += 0.5
                continue

            # During a UI animation YOLO can briefly leave a weak detection
            # on the king/rook's old square. Only castle origins get this
            # narrowly-scoped allowance; a confident piece blocks the match.
            if (
                square in castle_origins
                and confidence < CASTLE_SOFT_CONFLICT_CONFIDENCE
            ):
                uncertain_castle_squares += 1
                score += 0.1
                continue

            return None

        expected_type = expected_piece.symbol().lower()
        if actual_piece == expected_type and confidence >= MIN_CHANGED_SQUARE_CONFIDENCE:
            score += confidence
            if square in castle_destinations:
                confirmed_castle_destinations.add(square)
            continue

        # Allow one castle destination to be missed or weakly misclassified.
        # A strong conflicting detection is still rejected.
        if (
            square in castle_destinations
            and (
                actual_piece is None
                or confidence < CASTLE_SOFT_CONFLICT_CONFIDENCE
            )
        ):
            uncertain_castle_squares += 1
            score += 0.1
            continue

        return None

    # Each castle must have at least one confidently detected destination
    # (king OR rook), with no more than one uncertain changed square.
    for destination_group in castle_destination_groups:
        if not (destination_group & confirmed_castle_destinations):
            return None

    if castle_destination_groups:
        if uncertain_castle_squares > (
            len(castle_destination_groups)
            * MAX_UNCERTAIN_CASTLE_SQUARES_PER_MOVE
        ):
            return None
        score += 0.75 * len(castle_destination_groups)

    return score


def find_move_sequence(position, observed, confidence_grid):
    """Find a unique legal one- or two-ply path matching the observed board."""
    original = position.copy(stack=False)

    for depth in (1, 2):
        working = original.copy(stack=False)
        path = []
        matches = []

        def search(remaining):
            if len(matches) > 1:
                return

            if remaining == 0:
                score = transition_score(
                    original,
                    working,
                    observed,
                    confidence_grid,
                    tuple(path),
                )
                if score is not None:
                    matches.append((tuple(path), score))
                return

            for move in list(working.legal_moves):
                working.push(move)
                path.append(move)
                search(remaining - 1)
                path.pop()
                working.pop()

                if len(matches) > 1:
                    return

        search(depth)

        if len(matches) == 1:
            return matches[0][0], False
        if len(matches) > 1:
            return None, True

    return None, False


# ============================================================
# 11. SAVE FEN AND TRIGGER STOCKFISH
# ============================================================


def warn_if_king_sides_look_mirrored(position):
    """Print a diagnostic if both kings sit on the opposite home edges.

    This is only a warning: kings can legally travel deep into enemy territory.
    It is intended to catch the clear orientation failure shown in the supplied
    debug image/FEN, not to invalidate a valid endgame.
    """
    white_king = position.king(chess.WHITE)
    black_king = position.king(chess.BLACK)
    if white_king is None or black_king is None:
        return

    white_rank = chess.square_rank(white_king)
    black_rank = chess.square_rank(black_king)
    if white_rank >= 6 and black_rank <= 1 and position.fullmove_number <= 25:
        print(
            "WARNING: White king is on rank 7/8 while Black king is on rank 1/2. "
            "This may indicate that the captured board was not rotated into "
            "standard FEN orientation. Check last_board.jpg and the board "
            "orientation setting before trusting the engine result."
        )


def save_fen(position, engine_service, panel, player_color, force_analysis=False):
    warn_if_king_sides_look_mirrored(position)
    fen = position.fen(en_passant="fen")
    # Always show the synchronized board, including when the opponent is to move.
    if panel is not None and not panel.closed:
        try:
            panel._draw_move_preview(position, None)
        except Exception as preview_error:
            print("Board preview update warning:", preview_error)
    temporary_file = FEN_FILE.with_suffix(".tmp")
    temporary_file.write_text(fen + "\n", encoding="utf-8")
    temporary_file.replace(FEN_FILE)

    turn_name = "White" if position.turn == chess.WHITE else "Black"
    player_name = "White" if player_color == chess.WHITE else "Black"

    print("\n===================================")
    print("FEN UPDATED:", fen)
    print("Side to move:", turn_name)
    print("Your playing side:", player_name)
    print("===================================\n")

    if position.is_game_over(claim_draw=True):
        engine_service.invalidate()
        panel.set_game_over("Game over · No legal moves")
    elif position.turn == player_color and (position.move_stack or force_analysis):
        # The opponent has just moved; it is now the configured player's turn.
        print(f"Submitting {player_name}'s position to Stockfish (side to move: {turn_name}).")
        panel.set_position(fen)
        engine_service.submit(position, player_color)
    elif position.turn == player_color:
        # Initial position: do not analyse before the opponent has moved.
        print(f"Initial position detected. Waiting for the opponent's first move before analysing {player_name}.")
        engine_service.invalidate()
        panel.retain_last_analysis()
    else:
        # The player just moved: keep the most recent recommendation visible.
        print(f"It is {turn_name}'s turn. Keeping the latest {player_name} recommendation visible.")
        engine_service.invalidate()
        panel.retain_last_analysis()

def aggregate_coloured_start_samples(samples):
    """Majority-vote exact YOLO colour labels for startup synchronization."""
    matrix = [[None] * 8 for _ in range(8)]
    confidence = np.zeros((8, 8), dtype=np.float32)
    minimum_votes = max(2, int(np.ceil(len(samples) * 0.60)))

    for row in range(8):
        for col in range(8):
            votes = {}
            for sample in samples:
                symbol = sample["matrix"][row][col]
                score = float(sample["scores"][row, col])
                if symbol is not None and score >= YOLO_CONFIDENCE:
                    votes.setdefault(symbol, []).append(score)

            if not votes:
                continue

            ranked = sorted(
                votes.items(),
                key=lambda item: (len(item[1]), sum(item[1]) / len(item[1])),
                reverse=True,
            )
            symbol, values = ranked[0]
            if len(values) < minimum_votes:
                continue
            if len(ranked) > 1 and len(values) == len(ranked[1][1]):
                continue

            matrix[row][col] = symbol
            confidence[row, col] = float(sum(values) / len(values))

    return tuple(tuple(row) for row in matrix), confidence


def process_stable_position(position, observed, confidence_grid, engine_service, panel, player_color, coloured_observed=None, coloured_confidence=None):
    """Track a live board, including the first opponent move if capture starts late.

    If the analyzer starts before the game, the standard initial position is
    initialized as before. If it starts just after the opening move, it can
    reconstruct that legal opening move from the visible board (e.g. White's
    e4), then immediately analyse for Black. It also supports a position after
    the first two plies (e.g. 1.e4 e5) for a White player.
    """
    if position is None:
        exact_start = is_starting_position(
            observed, coloured_observed, coloured_confidence
        )
        type_only_start = is_starting_position_types(
            observed, confidence_grid
        )
        if exact_start or type_only_start:
            position = chess.Board()
            print("\nStarting position recognized.")
            if type_only_start and not exact_start:
                print(
                    "Startup used piece-type validation because YOLO's colour "
                    "labels were inconsistent. Legal game state supplies colours."
                )
            save_fen(position, engine_service, panel, player_color)
            return position, True

        print("Initial position not visible; checking a colour-verified opening position...")
        inferred, ambiguous = (None, False)
        if coloured_observed is not None and coloured_confidence is not None:
            if player_color == chess.BLACK:
                print(
                    "Black startup: matching the detected board against legal positions "
                    "after White's first move (e.g. 1.e4)."
                )
            inferred, ambiguous = bootstrap_position_from_opening(
                coloured_observed,
                coloured_confidence,
                max_plies=2,
            )

        if inferred is None and player_color == chess.BLACK:
            print(
                "Colour-aware opening match was not decisive; "
                "retrying with legal piece-type matching."
            )
            inferred, type_ambiguous = bootstrap_position_from_opening_types(
                observed,
                confidence_grid,
                max_plies=2,
            )
            ambiguous = ambiguous or type_ambiguous

        if inferred is not None:
            position = inferred
            if player_color == chess.BLACK and position.turn != chess.BLACK:
                print(
                    "Opening board reconstructed, but it is not Black's turn yet. "
                    "Keeping the position synchronized and waiting for White's next move."
                )
            san_moves = []
            replay = chess.Board()
            for move in position.move_stack:
                san_moves.append(replay.san(move))
                replay.push(move)

            print("Opening position reconstructed from the visible board:")
            print(" ".join(san_moves))
            print("Side to move:", "White" if position.turn == chess.WHITE else "Black")
            save_fen(position, engine_service, panel, player_color)
            return position, True

        if ambiguous:
            print(
                "The visible opening board matches multiple legal opening sequences. "
                "Trying a validated mid-game board initialization instead."
            )

        # If this is not the standard start or a recognizable first/second-ply
        # opening, support starting the analyzer in a later game position. This
        # is especially important for Black: White may already have played when
        # the analyzer starts, or the game may be well beyond the opening.
        # Do not use this fallback when the scan still resembles the untouched
        # opening: a missed 1.e4 pawn must not become a fake Black-to-move state.
        if coloured_observed is not None and coloured_confidence is not None:
            if looks_like_initial_or_early_opening(
                coloured_observed, coloured_confidence
            ):
                print(
                    "Board still resembles the initial/early opening, but its "
                    "move sequence is not yet certain. Waiting for a cleaner scan."
                )
            else:
                try:
                    position = build_position_from_detected_midgame(
                        coloured_observed, coloured_confidence, player_color
                    )
                    print("Starting from the currently visible mid-game board.")
                    save_fen(
                        position, engine_service, panel, player_color,
                        force_analysis=True
                    )
                    return position, True
                except Exception as sync_error:
                    print("Mid-game startup sync not accepted:", sync_error)

        print(
            "Waiting for a reliable starting/opening or mid-game position. "
            "Keep the full board visible or use REFRESH BOARD."
        )
        if player_color == chess.BLACK:
            print(
                "BLACK START TIP: the first White move must be visible and stable. "
                "The detector now keeps the screen pixels upright and maps only "
                "the square coordinates, so a flipped board does not turn the "
                "piece sprites upside down."
            )
        return None, False

    current_matrix = board_to_types(position)
    if observed == current_matrix:
        return position, True

    sequence, ambiguous = find_move_sequence(position, observed, confidence_grid)
    if ambiguous:
        print("Multiple legal move sequences matched. Previous FEN preserved.")
        return position, False
    if sequence is None:
        legal_castles = [
            position.san(move)
            for move in position.legal_moves
            if position.is_castling(move)
        ]
        print("Could not verify a unique legal move. Previous FEN preserved.")
        if legal_castles:
            print(
                "Legal castling option(s) from tracked position:",
                ", ".join(legal_castles),
                "| Castling-aware matching will retry automatically."
            )
        elif position.castling_rights:
            print(
                "No legal castle is currently available despite remaining castling rights. "
                "Check whether the king/rook path is blocked or in check."
            )
        else:
            print(
                "Tracked FEN has no castling rights. If the game board shows a legal castle, "
                "press REFRESH BOARD to resynchronize the tracked position first."
            )
        return position, False

    for move in sequence:
        is_castle = position.is_castling(move)
        san = position.san(move)
        position.push(move)
        if is_castle:
            print("Detected CASTLING move:", san)
        else:
            print("Detected move:", san)

    save_fen(position, engine_service, panel, player_color)
    return position, True

# ============================================================
# 12. GLOBAL F8 STOP SHORTCUT
# ============================================================


def start_stop_listener():
    def on_press(key):
        if key == keyboard.Key.f8:
            print("\nF8 pressed. Stopping analyzer...")
            stop_event.set()
            return False

    listener = keyboard.Listener(on_press=on_press)
    listener.start()
    return listener

# ============================================================
# 13. DISPLAY STOCKFISH RESULTS
# ============================================================


def handle_engine_results(engine_service, panel):
    for result in engine_service.get_results():
        result_type = result.get("type")

        if result_type == "status":
            panel.set_status(result.get("message", "Stockfish ready"))
            continue

        if result_type == "error":
            message = result.get("message", "Unknown Stockfish error")
            print("\n", message)
            panel.set_status(message)
            continue

        if result_type == "analysis":
            version = result.get("version")
            if not engine_service.is_latest(version):
                continue

            lines = result.get("lines", [])
            print("\n========== STOCKFISH ANALYSIS ==========")
            if not lines:
                print(result.get("status", "No available engine move"))
            else:
                for line in lines:
                    print(
                        f"{line['rank']}. {line['move']} ({line['uci']}) "
                        f"Eval {line['evaluation']} Depth {line['depth']}"
                    )
            print("========================================\n")
            panel.show_analysis(result)

# ============================================================
# 14. MAIN LIVE ANALYZER
# ============================================================


def main():
    global ROTATE_BOARD_180

    sct = None
    listener = None
    panel = None
    engine_service = None
    position = None

    try:
        stop_event.clear()
        refresh_requested_event.clear()
        FEN_FILE.write_text("Waiting for chessboard recognition...\n", encoding="utf-8")

        print("===================================")
        print("       LIVE CHESS ANALYZER")
        print("===================================")

        # Choose player colour and the visible board orientation separately.
        player_color, orientation_mode = choose_player_settings()
        player_name = "WHITE" if player_color == chess.WHITE else "BLACK"
        # Auto mode starts with the natural expectation that the player's own
        # pieces are at the bottom, then verifies it from YOLO colour detections.
        if orientation_mode == "auto":
            configured_rotation = (player_color == chess.BLACK)
        elif orientation_mode == "black":
            configured_rotation = True
        else:
            configured_rotation = False
        ROTATE_BOARD_180 = configured_rotation
        board_orientation = chess.BLACK if ROTATE_BOARD_180 else chess.WHITE
        print(f"\nPlaying as {player_name}.")
        print("Board orientation setting:", orientation_mode.upper())
        print(
            "Fallback normalization:",
            "rotate 180 degrees" if ROTATE_BOARD_180 else "no rotation",
        )
        print("The panel shows your selected side's best move after the opponent moves.")
        print("YOLO will analyse upright screen pixels; board orientation is normalized by square coordinates only.")
        print("You may start at the initial position, after the opponent first move, or in a mid-game position.")
        print("Your last recommendations remain visible while you make your move.")

        stockfish_path = find_stockfish_executable()
        print("Stockfish:", stockfish_path)

        model = load_model()

        # Start Stockfish on its own worker thread.
        engine_service = StockfishService(stockfish_path)
        engine_service.start()
        if not engine_service.wait_until_ready(timeout=25):
            raise RuntimeError("Stockfish did not start within 25 seconds.")
        if engine_service.start_error:
            raise RuntimeError(engine_service.start_error)

        sct = mss.mss()
        monitor = sct.monitors[1]
        print("Primary monitor:", monitor["width"], "x", monitor["height"])

        region, target_hwnd, target_title, site_keyword = select_chessboard(sct, monitor)

        # Auto-detect screen orientation from piece colours. This is important
        # for Black sessions: the selected player colour does NOT itself prove
        # how Chess.com is currently displaying the board.
        if orientation_mode == "auto":
            ROTATE_BOARD_180 = calibrate_board_orientation(
                sct, region, model, configured_rotation,
                target_hwnd, site_keyword, target_title, panel=None,
            )
        else:
            ROTATE_BOARD_180 = configured_rotation

        board_orientation = chess.BLACK if ROTATE_BOARD_180 else chess.WHITE
        print(
            "Using canonical FEN orientation:",
            "rotated 180 degrees" if ROTATE_BOARD_180 else "no rotation needed",
        )

        # The panel is persistent, topmost, and non-activating.
        refresh_requested_event.clear()
        panel = AnalysisPanel(region, monitor, player_color, board_orientation, refresh_requested_event)
        panel.set_player_color(player_color)
        panel.set_status("Stockfish connected · Waiting to synchronize the visible board")

        listener = start_stop_listener()

        print("\n===================================")
        print("       LIVE RECOGNITION ACTIVE")
        print("===================================")
        print("Press F8 anywhere to stop.")
        print("Switching away from Chrome pauses recognition; the panel stays visible.")
        print(
            "Board coordinate mapping:",
            "screen squares mapped 180 degrees into canonical FEN" if ROTATE_BOARD_180 else "screen squares already match canonical FEN",
        )
        print("YOLO image pixels remain unrotated so piece sprites stay upright.")
        print(
            "Analysis will be submitted when it is",
            "Black's turn." if player_color == chess.BLACK else "White's turn.",
        )

        candidate_matrix = None
        candidate_count = 0
        live_frame_history = deque(maxlen=LIVE_FRAME_WINDOW)
        last_processed_matrix = None
        last_attempted_matrix = None
        last_attempt_time = 0.0
        was_paused = False
        resume_after = 0.0

        while not stop_event.is_set():
            cycle_start = time.perf_counter()

            active = is_target_chrome_active(target_hwnd, site_keyword, target_title)
            if not active:
                if not was_paused:
                    _, active_title, _ = get_foreground_info()
                    print("\nRecognition paused. Active window:", active_title)
                    panel.set_paused(True)
                    was_paused = True

                candidate_matrix = None
                candidate_count = 0
                live_frame_history.clear()
                last_processed_matrix = None
                if refresh_requested_event.is_set():
                    panel.set_status("REFRESH QUEUED · Return to your Chess.com tab to scan the board")
                handle_engine_results(engine_service, panel)
                panel.pump()
                stop_event.wait(PAUSE_POLL_INTERVAL)
                continue

            if was_paused:
                print("\nChrome active. Resuming recognition...")
                was_paused = False
                panel.set_paused(False)
                candidate_matrix = None
                candidate_count = 0
                live_frame_history.clear()
                last_processed_matrix = None
                last_attempted_matrix = None
                resume_after = time.perf_counter() + RESUME_SETTLE_SECONDS

            if time.perf_counter() < resume_after:
                handle_engine_results(engine_service, panel)
                panel.pump()
                stop_event.wait(0.05)
                continue

            # Manual board refresh: reconstruct the full coloured position from
            # multiple live frames, then resume normal legal-move tracking from it.
            if refresh_requested_event.is_set():
                refresh_requested_event.clear()
                print("\nManual board refresh requested...")
                engine_service.invalidate()
                try:
                    refreshed_position = build_resynchronized_board(
                        sct, region, model, position, player_color,
                        target_hwnd, site_keyword, target_title, panel
                    )
                    position = refreshed_position

                    # Reset transient move-detection state around the recovered position.
                    recovered_matrix = board_to_types(position)
                    candidate_matrix = recovered_matrix
                    candidate_count = 0
                    live_frame_history.clear()
                    last_processed_matrix = recovered_matrix
                    last_attempted_matrix = None
                    last_attempt_time = 0.0

                    save_fen(
                        position, engine_service, panel, player_color,
                        force_analysis=True
                    )
                    panel.finish_refresh(
                        True,
                        "BOARD REFRESHED · Stockfish analysing your position"
                        if position.turn == player_color
                        else "BOARD REFRESHED · Position synchronized"
                    )
                    print("Manual refresh successful. Live tracking resumed.")
                except Exception as refresh_error:
                    print("Manual refresh failed:", refresh_error)
                    panel.finish_refresh(
                        False,
                        f"REFRESH FAILED · {str(refresh_error)[:95]}"
                    )
                # Give the UI and worker a chance to update before next frame.
                handle_engine_results(engine_service, panel)
                panel.pump()
                continue

            screenshot = np.array(sct.grab(region))
            frame = cv2.cvtColor(screenshot, cv2.COLOR_BGRA2BGR)

            raw_observed, raw_scores, annotated, detection_count = recognize_board(frame, model)
            live_frame_history.append({
                "matrix": raw_observed,
                "scores": raw_scores.copy(),
                "frame": frame.copy(),
            })

            # Wait for a full rolling window before deciding whether a square
            # is occupied. This filters one-frame/two-frame phantom pieces.
            if len(live_frame_history) < LIVE_FRAME_WINDOW:
                handle_engine_results(engine_service, panel)
                panel.pump()
                elapsed = time.perf_counter() - cycle_start
                remaining = INFERENCE_INTERVAL - elapsed
                if remaining > 0:
                    stop_event.wait(remaining)
                continue

            observed, consensus_confidence, uncertain_squares = aggregate_live_observations(
                list(live_frame_history)
            )
            scores = consensus_confidence

            if observed == candidate_matrix:
                candidate_count += 1
            else:
                candidate_matrix = observed
                candidate_count = 1

            now = time.perf_counter()
            is_stable = candidate_count >= STABLE_FRAMES_REQUIRED
            needs_processing = observed != last_processed_matrix
            retry_due = (
                observed == last_attempted_matrix
                and now - last_attempt_time >= RETRY_FAILED_POSITION_SECONDS
            )

            if is_stable and needs_processing and (
                observed != last_attempted_matrix or retry_due
            ):
                last_attempted_matrix = observed
                last_attempt_time = now
                occupied_count = sum(
                    piece is not None for row in observed for piece in row
                )
                print(
                    f"\nStable board consensus: {occupied_count} occupied squares; "
                    f"{detection_count} current-frame detections; "
                    f"{len(uncertain_squares)} uncertain squares"
                )
                if uncertain_squares:
                    print("Uncertain squares:", ", ".join(uncertain_squares[:12]))
                cv2.imwrite(str(RAW_BOARD_IMAGE_FILE), frame)
                # Save the original screen orientation. FEN normalization is
                # coordinate-only; rotating this debug image would turn the
                # upright Chess.com piece sprites upside down.
                cv2.imwrite(str(BOARD_IMAGE_FILE), frame)
                cv2.imwrite(str(DETECTION_IMAGE_FILE), annotated)

                coloured_observed = None
                coloured_confidence = None
                if position is None:
                    # Opening bootstrap must verify exact piece colours as well
                    # as piece types, preventing a mirrored mid-game board from
                    # being mistaken for a one- or two-ply opening position.
                    colour_samples = []
                    for sample in list(live_frame_history):
                        colour_matrix, colour_scores, _colour_annotated, _colour_count = (
                            recognize_coloured_board(sample["frame"], model)
                        )
                        colour_samples.append({
                            "matrix": colour_matrix,
                            "scores": colour_scores,
                        })
                    if colour_samples:
                        coloured_observed, coloured_confidence = (
                            aggregate_coloured_start_samples(colour_samples)
                        )
                        if position is None:
                            panel.show_detected_board(
                                coloured_observed,
                                "BOARD DETECTED · Checking Black/White orientation and FEN..."
                                if player_color == chess.BLACK
                                else "BOARD DETECTED · Checking position and FEN...",
                            )

                position, accepted = process_stable_position(
                    position, observed, scores,
                    engine_service, panel, player_color,
                    coloured_observed, coloured_confidence,
                )
                if accepted:
                    last_processed_matrix = observed

            handle_engine_results(engine_service, panel)
            panel.pump()

            elapsed = time.perf_counter() - cycle_start
            remaining = INFERENCE_INTERVAL - elapsed
            if remaining > 0:
                stop_event.wait(remaining)

    except KeyboardInterrupt:
        print("\nKeyboard interruption received.")
    except Exception as exc:
        print("\nERROR:", repr(exc))
        print("\nFULL TRACEBACK (this identifies the exact failing line):")
        traceback.print_exc()
    finally:
        stop_event.set()

        if listener is not None:
            listener.stop()
            listener.join(timeout=1.0)

        if engine_service is not None:
            print("\nStopping Stockfish...")
            engine_service.close()

        if panel is not None:
            panel.close()

        if sct is not None:
            sct.close()

        cv2.destroyAllWindows()

        print("\n===================================")
        print("         ANALYZER STOPPED")
        print("===================================")
        if position is not None:
            print("Last recognized FEN:")
            print(position.fen(en_passant="fen"))
        print("FEN file:", FEN_FILE)
        print("Debug board:", BOARD_IMAGE_FILE)
        print("Detection image:", DETECTION_IMAGE_FILE)
        print("Raw board crop:", RAW_BOARD_IMAGE_FILE)


if __name__ == "__main__":
    main()
