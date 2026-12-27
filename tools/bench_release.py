"""Offline UI workload with deterministic, disposable documents."""
from pathlib import Path
import sys, tempfile, time, statistics, json
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from smartbox.core import Store, engine

def run():
    assert engine
    with tempfile.TemporaryDirectory() as tmp:
        s=Store(tmp,file_library_only=True)
        try:
            with s.db:
                s.db.executemany("INSERT INTO files(id,path,hash,updated,text,hashtags,size,mtime) VALUES(?,?,?,?,?,?,?,?)",
                    [(str(i),f"demo{i%4}/{i}.txt",str(i%500),i,"课程内容"*1000+("指针" if i%10==0 else "算法"),'["课程"]',12006,1) for i in range(600)])
                s.db.execute("INSERT INTO hashtag_edges VALUES('教学','课程')")
            def listing():
                docs=s.documents()
                c=s.catalog(docs=docs)
                assert c['stats']['unique_count']==len(docs)==500
            def search():
                rows,_=s.search('指针',semantic=False,public_only=True,hashtags=['教学'])
                assert len(rows)==50,len(rows)
            def progress():
                assert s.processing()['read_pending']==500
            def scoped():
                assert len(s.documents(workspace='demo0'))==125
            def state():
                docs, counts = s.documents_with_progress()
                assert s.catalog(docs=docs)['stats']['unique_count']==counts['read_pending']==500
            def details():
                assert len(s.processing_details()['files'])==500
            for fn in [listing,search,progress,state,scoped,details]:
                fn()
                times=[]
                for _ in range(20):
                    start=time.perf_counter()
                    fn()
                    times.append((time.perf_counter()-start)*1000)
                print(fn.__name__, "median_ms",round(statistics.median(times),2),"p95_ms",round(sorted(times)[18],2))
        finally:
            s.db.close()
if __name__=="__main__":
    run()
