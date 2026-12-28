CREATE TABLE IF NOT EXISTS vault_members(id TEXT PRIMARY KEY,root TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS files(id TEXT PRIMARY KEY,path TEXT,hash TEXT,size INTEGER,mtime REAL,
            text TEXT DEFAULT '',summary TEXT DEFAULT '',project TEXT DEFAULT '待整理',tags TEXT DEFAULT '[]',
            state TEXT DEFAULT 'pending',error TEXT DEFAULT '',deleted INTEGER DEFAULT 0,revision INTEGER DEFAULT 1,
            updated REAL,manual INTEGER DEFAULT 0);
          CREATE UNIQUE INDEX IF NOT EXISTS active_paths ON files(path) WHERE deleted=0;
          CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY AUTOINCREMENT,at REAL,kind TEXT,path TEXT,detail TEXT);
          CREATE TABLE IF NOT EXISTS event_workspaces(event_id INTEGER,workspace TEXT,PRIMARY KEY(event_id,workspace));
          CREATE INDEX IF NOT EXISTS workspace_activity ON event_workspaces(workspace,event_id);
          CREATE TABLE IF NOT EXISTS feedback(id INTEGER PRIMARY KEY AUTOINCREMENT,at REAL,file_id TEXT,note TEXT,project TEXT);
          CREATE TABLE IF NOT EXISTS presentation_exports(
            pdf_hash TEXT PRIMARY KEY, slide_id TEXT NOT NULL, independent_tags TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS zip_cache(hash TEXT PRIMARY KEY,kind TEXT,brief TEXT);
          CREATE TABLE IF NOT EXISTS file_understanding(hash TEXT PRIMARY KEY, metadata TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS file_search_history(
            workspace TEXT NOT NULL, key TEXT NOT NULL, term TEXT NOT NULL, at REAL NOT NULL,
            PRIMARY KEY(workspace,key));
