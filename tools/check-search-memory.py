"""Sample Windows process memory during a local search on a temporary index."""
import pathlib,os,sys,sqlite3,tempfile,subprocess,ctypes,threading
from ctypes import wintypes as w
root=pathlib.Path(__file__).resolve().parents[1]
if len(sys.argv)==1:
    source=pathlib.Path(os.environ['APPDATA'])/'SmartBox/index.sqlite3'
    with tempfile.TemporaryDirectory() as tmp:
        db=sqlite3.connect(source.as_uri()+'?mode=ro',uri=True)
        copy=sqlite3.connect(pathlib.Path(tmp)/'index.sqlite3')
        db.backup(copy)
        db.close()
        copy.close()
        for mode in ['ref','rust','rust','ref']:
            subprocess.run([sys.executable,'-B',__file__,tmp,mode],check=True)
    sys.exit()
sys.path.insert(0,str(root))
if sys.argv[2]=='rust':
    sys.path.insert(0,str(root/'build/engine'))
from smartbox import core
assert bool(core.engine)==(sys.argv[2]=='rust')
class Memory(ctypes.Structure):
    _fields_=[('size',w.DWORD),('faults',w.DWORD)]+[(key,ctypes.c_size_t) for key in 'peak working p1 p2 p3 p4 page peakpage private'.split()]
def mem():
    data=Memory()
    data.size=ctypes.sizeof(data)
    if not ctypes.windll.psapi.GetProcessMemoryInfo(w.HANDLE(-1),ctypes.byref(data),data.size):
        raise ctypes.WinError()
    return [round(getattr(data,key)/1048576,2) for key in ['peak','working','private']]
s=core.Store(sys.argv[1],file_library_only=True)
samples=[]
done=threading.Event()
def sample():
    while not done.wait(.003):
        samples.append(mem())
thread=threading.Thread(target=sample)
thread.start()
before=mem()
samples.append(before)
try:
    r=s.search('指针',semantic=False,public_only=True)[0]
    samples.append(mem())
finally:
    done.set()
    thread.join()
print(sys.argv[2],len(r),'hits',len(samples),'samples',
      'working set MiB',before[1],max(s[1] for s in samples),
      'private MiB',before[2],max(s[2] for s in samples),flush=True)
s.db.close()
