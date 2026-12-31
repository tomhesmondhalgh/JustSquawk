# Build with: pyinstaller packaging/justsquawk.spec   (Windows only)
#
# A folder rather than a single file: a single file unpacks itself to a temporary
# folder on every launch, which is slower and upsets virus scanners.
from pathlib import Path
from PyInstaller.utils.hooks import collect_all, copy_metadata

root = Path(SPECPATH).parent
datas = [(str(root / "config.example.json"), "."), (str(root / "words_en.txt.gz"), "."),
         (str(root / "LICENSE"), ".")]
binaries, hidden = [], ["pystray._win32"]
for package in ("onnx_asr", "onnxruntime", "faster_whisper", "ctranslate2",
                "sounddevice", "_sounddevice_data", "hf_xet"):
    d, b, h = collect_all(package)
    datas += d; binaries += b; hidden += h
datas += copy_metadata("huggingface_hub") + copy_metadata("onnx_asr")

a = Analysis([str(root / "flow.py")], pathex=[str(root)], datas=datas,
             binaries=binaries, hiddenimports=hidden,
             excludes=["matplotlib", "torch", "pytest", "IPython"])
exe = EXE(PYZ(a.pure), a.scripts, exclude_binaries=True, name="JustSquawk",
          console=False, icon=str(root / "packaging" / "justsquawk.ico"))
COLLECT(exe, a.binaries, a.datas, name="JustSquawk")
