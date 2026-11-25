import subprocess
from pathlib import Path

def compile_all_ui_files():
    # Find the project root directory
    root_dir = Path(__file__).parent.parent.resolve()
    
    # 1. Define where your source .ui files are located
    ui_dir = root_dir / "src" / "visverity"  # Change to root_dir if files are scattered
    

    print("Checking for .ui files to compile...")
    
    # Glob searches recursively for an arbitrary number of .ui files
    ui_files = list(ui_dir.rglob("*.ui"))
    
    if not ui_files:
        print(f"No .ui files found in {ui_dir}")
        return

    for ui_file in ui_files:
        # Generate an output name like: ui_main_window.py
        py_file = ui_file.parent / f"ui_{ui_file.stem}.py"
        
        # Optimization: Only compile if the .ui file is newer than the .py file
        if not py_file.exists() or ui_file.stat().st_mtime > py_file.stat().st_mtime:
            print(f" Compiling: {ui_file.name} -> {py_file.relative_to(root_dir)}")
            
            # Execute the PySide6 compiler command
            subprocess.run(["pyside6-uic", str(ui_file), "-o", str(py_file)], check=True)
        else:
            print(f" Up to date: {ui_file.name}")

if __name__ == "__main__":
    compile_all_ui_files()