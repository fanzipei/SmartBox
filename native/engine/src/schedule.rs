//! One clock for the desktop service. Python supplies only the actual job bodies.
use std::sync::{Condvar, Mutex};
use std::time::{Duration, Instant};
const SCAN: usize = 0;
const READER: usize = 3;
const AI: usize = 4;
const FLOW: usize = 5;
#[derive(Clone, Copy)]
struct Lane {
    due: Instant,
    running: bool,
    dirty: bool,
    quiet: bool,
}
struct State {
    lanes: [Lane; 6],
    stop: bool,
    watch_until: Instant,
    settle: Instant,
}
pub struct Scheduler {
    state: Mutex<State>,
    signal: Condvar,
}
impl Scheduler {
    pub fn new() -> Self {
        let now = Instant::now();
        Self {
            state: Mutex::new(State {
                lanes: [Lane {
                    due: now,
                    running: false,
                    dirty: true,
                    quiet: false,
                }; 6],
                stop: false,
                watch_until: now,
                settle: now + Duration::from_secs(6),
            }),
            signal: Condvar::new(),
        }
    }
    pub fn changed(&self) {
        let mut s = self.state.lock().unwrap();
        let now = Instant::now();
        for lane in &mut s.lanes[READER..] {
            lane.dirty = true;
            lane.due = lane.due.min(now + Duration::from_millis(200));
        }
        self.signal.notify_all();
    }
    pub fn heartbeat(&self, watch: bool, scan: bool) {
        let mut s = self.state.lock().unwrap();
        let now = Instant::now();
        let lost = !watch && s.watch_until > now;
        s.watch_until = if watch {
            now + Duration::from_secs(8)
        } else {
            now
        };
        if scan || lost {
            s.settle = now + Duration::from_secs(7);
            for lane in &mut s.lanes[..READER] {
                lane.dirty = true;
                lane.due = now;
            }
        }
        self.signal.notify_all();
    }
    pub fn wait(&self, index: usize) -> bool {
        let mut s = self.state.lock().unwrap();
        loop {
            if s.stop {
                return false;
            }
            let mut due = s.lanes[index].due;
            let now = Instant::now();
            if index < READER {
                if s.watch_until > now {
                    due = due.min(s.watch_until);
                } else if s.lanes[index].quiet {
                    due = now;
                }
            }
            if due <= now && !s.lanes[index].running {
                s.lanes[index].running = true;
                s.lanes[index].dirty = false;
                return true;
            }
            let timeout = due
                .saturating_duration_since(now)
                .max(Duration::from_millis(10));
            s = self.signal.wait_timeout(s, timeout).unwrap().0;
        }
    }
    pub fn finish(&self, index: usize, worked: bool, failed: bool) {
        let mut s = self.state.lock().unwrap();
        let now = Instant::now();
        let quiet = s.watch_until > now && s.settle <= now;
        let lane = &mut s.lanes[index];
        lane.running = false;
        lane.quiet = quiet && !failed && !lane.dirty;
        let ms = match index {
            _ if failed => 5000,
            AI if worked => 3000,
            READER if worked => 50,
            FLOW if worked => 300,
            _ if lane.dirty => 200,
            SCAN..READER if !quiet => {
                if index == 2 {
                    3000
                } else {
                    2000
                }
            }
            _ => 60_000,
        };
        lane.due = now + Duration::from_millis(ms);
        lane.dirty |= worked && index >= READER;
        self.signal.notify_all();
    }
    pub fn retire(&self) -> bool {
        let mut s = self.state.lock().unwrap();
        if Instant::now() < s.settle || s.lanes.iter().any(|l| l.running || l.dirty) {
            return false;
        }
        s.stop = true;
        self.signal.notify_all();
        true
    }
    pub fn stop(&self) {
        self.state.lock().unwrap().stop = true;
        self.signal.notify_all();
    }
}
