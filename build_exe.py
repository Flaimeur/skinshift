"""Build dist/SkinShift-windows.zip: SkinShift.exe with its libraries, no Python needed.

pip install pyinstaller pillow numpy, then: python build_exe.py
"""
import os
import shutil

HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE)                   # before the import: PyInstaller remembers the folder it was imported from

import PyInstaller.__main__  # noqa: E402

PyInstaller.__main__.run([
    'app.pyw', '--name=SkinShift', '--windowed', '--noconfirm', '--clean', '--icon=assets/logo.ico',
    '--contents-directory=.',        # the app keeps its files (assets, cache, settings) next to its modules
    '--add-data=assets;assets', '--add-data=standard_9999999_P.pak;.', '--add-data=skin_meshes_seen.json;.',
])
shutil.make_archive('dist/SkinShift-windows', 'zip', 'dist', 'SkinShift')
print('dist/SkinShift-windows.zip')
