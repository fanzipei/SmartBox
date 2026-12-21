"""Compare native and reference code on a private database copy; never change source files."""
import sqlite3, os, time, pathlib, tempfile, sys, statistics, json
from unittest.mock import patch
root=pathlib.Path(__file__).resolve().parents[1]
sys.path[:0]=[str(root),str(root/'build'/'engine')]
from smartbox import core

def main():
    native=core.engine
    assert native
    source=pathlib.Path(os.environ['APPDATA'])/'SmartBox/index.sqlite3'
    with tempfile.TemporaryDirectory() as tmp:
        copy=pathlib.Path(tmp)/'index.sqlite3'
        legacy=pathlib.Path(tmp)/'legacy'
        legacy.mkdir()
        with sqlite3.connect(source.as_uri()+'?mode=ro',uri=True) as db, sqlite3.connect(copy) as dest:
            db.backup(dest)
            ref=sqlite3.connect(legacy/'index.sqlite3')
            dest.backup(ref)
            ref.close()
        db.close()
        dest.close()
        store=core.Store(tmp,file_library_only=True)
        with patch.object(core,'engine',None):
            reference=core.Store(legacy,file_library_only=True)
        stores={'rust':store,'ref':reference}
        try:
            # rank_score decays continuously, so compare both at the same instant.
            with patch('time.time',return_value=time.time()):
                assert store.documents()==reference.documents()
                for scope in ('','成果库','文档材料','PPT'):
                    assert store.workflow_view(scope)==reference.workflow_view(scope)
            count,changed,missing=native.diff(store.vault,copy)
            print('Snapshot:',count,len(changed),len(missing),flush=True)
            assert not changed and not missing,'run again when the library is stable'
            queries=['指针','RoboCup','教学','合同','项目负责人','地图可视化','论文流程图','数据要素','项目申报','图神经网络','C语言','海运','专利','人工智能','获奖证书','graph learning','POI 推荐','接口测试','合同协议']
            times={k:[] for k in ('scan_ref','scan_rust','query_ref','query_rust','hash_ref','hash_rust')}
            def run(mode,key,fn):
                with patch.object(core,'engine',native if mode=='rust' else None):
                    t=time.perf_counter()
                    result=fn()
                    times[key+'_'+mode].append((time.perf_counter()-t)*1000)
                    return result
            for i in range(8):
                for mode in ('rust','ref') if i%2 else ('ref','rust'):
                    run(mode,'scan',stores[mode].scan)
                    assert not stores[mode].scan_error,stores[mode].scan_error
            hits=0
            for i,q in enumerate(queries):
                def search():
                    rows,_=stores['rust' if core.engine else 'ref'].search(q,semantic=False,public_only=True)
                    return [(r['id'],r.get('search_excerpt')) for r in rows]
                first,second=[run(mode,'query',search) for mode in (('rust','ref') if i%2 else ('ref','rust'))]
                assert first==second,q
                hits+=len(first)
            print('Matching result lists and excerpts:',len(queries),'queries',hits,'hits',flush=True)
            import tracemalloc
            for mode in ('ref','rust'):
                with patch.object(core,'engine',native if mode=='rust' else None):
                    tracemalloc.start()
                    stores[mode].search('指针',semantic=False,public_only=True)
                    print(mode,'Python peak MiB',round(tracemalloc.get_traced_memory()[1]/1048576,2),flush=True)
                    tracemalloc.stop()
            if '--skip-hash' in sys.argv:
                return
            n=0
            for r in store.db.execute('select path,hash,size from files where deleted=0 order by size desc'):
                path=store.safe_path(r['path'])
                def checksum():
                    return core.digest(path)
                for mode in ('rust','ref') if n%2 else ('ref','rust'):
                    assert run(mode,'hash',checksum)==r['hash']
                n+=1
                if n>=10:break
            print('Matching checksums:',n)
            print({key:round(statistics.median(values),2) for key,values in times.items()})
        finally:
            store.db.close()
            reference.db.close()
if __name__=='__main__':
    main()

