import ctypes, platform, traceback, os
dll = os.path.join(r"D:\SY(3rd sem)\FODS\FODS CP\plagarism-fods-main\des", "plagiarism.dll")
print("Python executable:", platform.python_version())
print("Python arch:", platform.architecture())
print("Trying full-path load:", dll)
try:
    lib = ctypes.CDLL(dll)
    print("✅ OK: loaded")
except Exception as e:
    print("❌ Load failed:", e)
    traceback.print_exc()
