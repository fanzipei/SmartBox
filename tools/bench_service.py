"""Compare packaged services using only disposable, synthetic files and loopback HTTP."""
from pathlib import Path
from http.client import HTTPConnection
import ctypes, json, os, secrets, statistics, subprocess, sys, tempfile, time


def memory(child):
    if os.name != 'nt':
        return {}
    from ctypes import wintypes as w
    class Info(ctypes.Structure):
        _fields_ = [('cb', w.DWORD), ('pf', w.DWORD)] + [
            (name, ctypes.c_size_t) for name in 'peak ws p1 p2 p3 p4 page peakpage private'.split()]
    data = Info()
    data.cb = ctypes.sizeof(data)
    query = ctypes.windll.psapi.GetProcessMemoryInfo
    query.argtypes = [w.HANDLE, ctypes.POINTER(Info), w.DWORD]
    assert query(int(child._handle), ctypes.byref(data), data.cb)
    return {k:round(getattr(data,k) / 2**20, 1) for k in ('ws','peak','private')}


def run(worker):
    binary = worker / ('smartbox-service.exe' if os.name=='nt' else 'smartbox-service')
    with tempfile.TemporaryDirectory() as tmp:
        vault, home = Path(tmp)/'vault', Path(tmp)/'data'
        for n in range(4):
            (vault / f'demo{n}').mkdir(parents=True)
        for i in range(600):
            p = vault / f'demo{i%4}/{i:04d}.txt'
            p.write_text(f'{i%500} '+ ('指针' if i%10==0 else '算法')+'练习题'*300, encoding='utf8')
            os.utime(p, (time.time()-30,)*2)
        key = secrets.token_hex(32)
        with subprocess.Popen([binary,'--home',home,'--default-vault',vault,'--port','0'],
             env=dict(os.environ, SMARTBOX_DESKTOP_KEY=key, PYTHONIOENCODING='utf-8'),
             stdout=subprocess.PIPE, cwd=worker,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)) as child:
            try:
                port=int(child.stdout.readline().strip().split(b':')[-1])
                def api(route,obj=None):
                    conn=HTTPConnection('127.0.0.1',port,timeout=15)
                    try:
                        conn.request('GET' if obj is None else 'POST','/api/'+route,
                            json.dumps(obj) if obj is not None else None,
                            {'Authorization':'Bearer '+key,'Content-Type':'application/json'})
                        response=conn.getresponse()
                        raw=response.read()
                        assert response.status==200,raw[:200]
                        return json.loads(raw)
                    finally:
                        conn.close()
                api('vault',dict(vault=str(vault),confirm_switch=True))
                api('settings',dict(base_url='http://127.0.0.1:1/v1',model='offline',ai_enabled=False))
                api('runtime',dict(scan=True,watch=True))
                deadline=time.monotonic()+180
                while time.monotonic()<deadline:
                    state=api('state')
                    if len(state['files'])==500 and state['processing']['read_done']==500:
                        break
                    time.sleep(.5)
                else:
                    raise RuntimeError(state['processing'])
                time.sleep(1)
                print(str(worker), 'ready MiB', memory(child),flush=True)
                for route,obj,count in [('state',None,500),('state?workspace=demo0',None,125),('processing',None,500),('search',dict(query='指针',semantic=False),50)]:
                    timings=[]
                    for _ in range(21):
                        start=time.perf_counter()
                        response=api(route,obj)
                        timings.append((time.perf_counter()-start)*1000)
                        assert len(response['files'])==count,(route,len(response['files']))
                    print(route, 'median ms',round(statistics.median(timings[1:]),2),'p95',round(sorted(timings[1:])[18],2),flush=True)
                print('after MiB',memory(child),flush=True)
            finally:
                child.terminate()
                child.wait(10)


if __name__=='__main__':
    for arg in sys.argv[1:]:
        run(Path(arg).resolve())
