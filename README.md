# ♟️ Live Chess Game Analyzer

\<p align="center">   \*\*Computer Vision Meets Chess Engine Analysis\*\* \</p>

\<p align="center">   ![Python]\([https://img.shields.io/badge/Python-3.12-blue?logo=python](https://img.shields.io/badge/Python-3.12-blue?logo=python))   ![YOLO]\([https://img.shields.io/badge/YOLO-Object%20Detection-purple](https://img.shields.io/badge/YOLO-Object%20Detection-purple))   ![Stockfish]\([https://img.shields.io/badge/Engine-Stockfish-lightgrey](https://img.shields.io/badge/Engine-Stockfish-lightgrey))   ![Platform]\([https://img.shields.io/badge/Platform-Windows-blue?logo=windows](https://img.shields.io/badge/Platform-Windows-blue?logo=windows))   ![Version]\([https://img.shields.io/badge/Version-1.0.0-success](https://img.shields.io/badge/Version-1.0.0-success)) \</p>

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

\<badge>Latest Release: v1.0.0\</badge>

[**⬇️ Download for Windows**](https://github.com/harshal-N/Live-Chess-Game-Analyzer/releases/latest)

### Installation

1. Download the RAR archive from the Releases page.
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

## 🔮 Future Improvements

- Improved chess piece detection.
- Enhanced board recognition.
- Better move explanations.
- Additional analysis features.
- Improved user interface.

---

\<p align="center">
&#x20; \*\*♟️ Live Chess Game Analyzer\*\*
\</p>
