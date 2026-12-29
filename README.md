# ♟️ Live Chess Game Analyzer

<p align="center">
  <strong>Computer Vision Meets Chess Engine Analysis</strong>
</p>

<p align="center">
  <a href="https://www.python.org/">
    <img src="https://img.shields.io/badge/Python-3.12-3776AB?style=for-the-badge&amp;logo=python&amp;logoColor=white" alt="Python">
  </a>
  <a href="https://www.ultralytics.com/">
    <img src="https://img.shields.io/badge/YOLO-Object_Detection-8A2BE2?style=for-the-badge" alt="YOLO">
  </a>
  <a href="https://stockfishchess.org/">
    <img src="https://img.shields.io/badge/Stockfish-Chess_Engine-333333?style=for-the-badge" alt="Stockfish">
  </a>
  <a href="https://www.microsoft.com/windows">
    <img src="https://img.shields.io/badge/Platform-Windows-0078D6?style=for-the-badge&amp;logo=windows&amp;logoColor=white" alt="Windows">
  </a>
  <img src="https://img.shields.io/badge/Release-v1.0.0-2ea44f?style=for-the-badge" alt="Version 1.0.0">
</p>

## 📌 Overview

Live Chess Game Analyzer is a Python-based application that uses computer vision to recognize chess pieces from a captured digital chessboard and analyzes the resulting position using the Stockfish chess engine.

It provides recommended moves and supports both White and Black perspectives.

## ✨ Features

- **Automatic Board Capture** – Select an 8×8 chessboard directly from your screen.
- **YOLO Piece Detection** – Recognizes and classifies chess pieces.
- **Stockfish Integration** – Analyzes chess positions and recommends strong moves.
- **White & Black Support** – Analyze positions from either playing side.
- **Move Recommendations** – Displays suggested moves through an analysis interface.
- **Visual Interface** – Floating analysis panel for easy viewing.

## 🛠️ Built With

| Technology   | Purpose                 |
| ------------ | ----------------------- |
| Python       | Application development |
| YOLO         | Chess piece recognition |
| PyTorch      | Deep learning           |
| OpenCV       | Image processing        |
| MSS          | Screen capture          |
| python-chess | Chess position handling |
| Stockfish    | Chess engine            |
| Tkinter      | Graphical interface     |

## ⚙️ How It Works

The application follows this process:

**Screen Capture → Image Processing → YOLO Detection → Board Position Recognition → Stockfish Analysis → Move Recommendations**

## 📥 Download

**Latest Release:** v1.0.0

[**⬇️ Download for Windows**](https://github.com/harshal-N/Live-Chess-Game-Analyzer/releases/latest)

### Installation

1. Download the ZIP archive from the Releases page.
2. Extract it using WinRAR or 7-Zip.
3. Open the extracted `ChessAnalyzer` folder.
4. Run `ChessAnalyzer.exe`.
5. Select your playing side and follow the instructions.

**Note:** Keep the entire extracted folder together. Do not delete or move the `_internal` folder. An internet connection may be required for the initial YOLO model download.

## ⚠️ Fair Play Disclaimer

This application is intended for **educational purposes, personal practice and offline chess analysis**.

- Do not use this application during official chess tournaments.
- Do not use it during rated or ranked online matches.
- Using external engine assistance during competitive games violates the fair-play rules of many chess platforms and tournaments.
- Such use may result in account suspension, disqualification or other penalties.

**Play fair. Use responsibly.**

## 🔄 Board Refresh & Troubleshooting

The application includes a **Refresh Board** button to update the detected chessboard position.

You may need to click **Refresh Board** in the following situations:

- **Opponent Castles:** After your opponent performs castling, refresh the board so the updated king and rook positions are detected.
- **No Moves Displayed:** If the analyzer does not display any recommended moves, click Refresh Board to re-detect the current position.
- **Board Not Updated:** If the displayed position or recommendations appear outdated or incorrect, refresh the board.

**Tip:** Always make sure the complete chessboard is visible before refreshing.

## 🌐 Browser Compatibility

**Currently supported browser:**
- Google Chrome

**Supported chess platforms:**
- Chess.com
- Lichess

The application uses screen capture and active-window detection to recognize the chessboard. Make sure your chess game is open in Google Chrome before starting the analyzer.

Other browsers are not officially supported in this release.

## 📸 Application Preview

<p align="center">
  <img src="main-analyzer.webp"
       alt="Live Chess Game Analyzer"
       width="900">
</p>

<p align="center">
  <strong>♟️ Live Chess Game Analyzer</strong>
</p>
