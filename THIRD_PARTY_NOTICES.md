# Third-Party Notices

Live Chess Game Analyzer uses third-party software, model weights, and tools.
Their names and trademarks belong to their respective owners. This document
identifies the main direct dependencies visible in the project source and
build script; it is not a complete scan of every transitive package or file
bundled by PyInstaller.

## Important licensing checks before distributing a build

### 1. Ultralytics

The application imports and uses the `ultralytics` package for YOLO inference.

- Project: https://github.com/ultralytics/ultralytics
- License: GNU Affero General Public License v3.0 (AGPL-3.0)
- License information: https://www.ultralytics.com/license
- AGPL license text: https://www.gnu.org/licenses/agpl-3.0.html

Ultralytics states that use under its free AGPL license requires the complete
project to be open-sourced under AGPL-3.0; an Enterprise license is the
alternative where those terms are not suitable. Review the current terms and
confirm that the source files, model usage, and distribution method comply.
Do not assume that publishing only some files automatically satisfies the
license.

### 2. python-chess

The application imports `chess` and `chess.engine` from the `python-chess`
package.

- Project/package: https://pypi.org/project/python-chess/
- License: GNU General Public License v3.0 or later (GPL-3.0-or-later)
- GPL license text: https://www.gnu.org/licenses/gpl-3.0.html

Check the license of the exact installed package version and include the
required license and source notices when redistributing the application.

### 3. Stockfish

The build script bundles a local `stockfish.exe` into the PyInstaller
application.

- Project: https://github.com/official-stockfish/Stockfish
- License: GNU General Public License v3.0 (GPL-3.0)
- License text: https://www.gnu.org/licenses/gpl-3.0.html
- Official terms/source information:
  https://github.com/official-stockfish/Stockfish#terms-of-use

**Required release-specific details — complete these before distributing
the next EXE archive:**

- Stockfish version: [FILL IN THE EXACT VERSION]
- Binary source/download page: [FILL IN THE EXACT URL]
- Matching source code tag/commit/archive: [FILL IN THE EXACT SOURCE]
- Date/build identifier, if provided: [FILL IN]

Stockfish's distribution terms require the license and the complete
corresponding source code, or a pointer to the source that can generate the
exact binary being distributed. A link to the general Stockfish homepage
alone is not a substitute for identifying the source corresponding to the
bundled executable. Include the GPL-3.0 license text and the matching source
or precise source pointer with the downloadable release.

### 4. YOLO model weights

The application downloads `yolov8n/best.pt` from:

- Model repository: https://huggingface.co/honi05/chess-piece-yolo
- Repository metadata currently declares: CC0-1.0

The model repository's license declaration applies to the material covered
by that repository's license. Review the model card and file history before
redistributing downloaded weights. The Ultralytics software license remains
a separate consideration.

## Other direct Python dependencies

The following are direct dependencies listed in the app's imports or build
script. License identifiers below are based on the projects' published
license information; check the exact version installed in the EXE build and
retain the license files/notices supplied with that version.

| Component | Purpose | Published license / notice |
|---|---|---|
| PyTorch (`torch`) | Deep-learning runtime | BSD-3-Clause for the main project; PyTorch distributions also include third-party components and notices |
| Torchvision | Computer-vision operators used by the YOLO stack | BSD-3-Clause |
| OpenCV (`opencv-python`) | Image processing | Apache-2.0 for OpenCV 4.5.0 and later; older versions use 3-Clause BSD |
| NumPy | Numerical arrays | BSD-3-Clause |
| MSS | Screen capture | MIT |
| Hugging Face Hub | Downloads the model weights | Apache-2.0 |
| pynput | Keyboard input/listening | LGPL-3.0 |
| PyInstaller | Build-time executable packaging | GPL-2.0 with a bootloader exception; see PyInstaller's explanation for the exception and bundled executable terms |

Project/license references:

- PyTorch: https://github.com/pytorch/pytorch
- Torchvision: https://github.com/pytorch/vision
- OpenCV: https://opencv.org/license/
- NumPy: https://numpy.org/license/
- MSS: https://github.com/BoboTiG/python-mss
- Hugging Face Hub: https://github.com/huggingface/huggingface_hub
- pynput: https://pypi.org/project/pynput/
- PyInstaller: https://www.pyinstaller.org/en/stable/license.html

## Distribution checklist

Before publishing a new Windows release:

1. Record the exact versions of all direct and transitive dependencies used
   in the build.
2. Review the licenses of the exact packages bundled in `dist/ChessAnalyzer`.
3. Include required license texts and copyright notices in the release
   archive, not only in this GitHub repository.
4. Complete the Stockfish version and exact matching source information above.
5. Confirm that the overall distribution complies with the Ultralytics
   AGPL-3.0 and python-chess GPL-3.0-or-later terms.

This notice is an informational inventory, not legal advice and not a
replacement for the full license texts or source-distribution requirements
of the respective projects.
