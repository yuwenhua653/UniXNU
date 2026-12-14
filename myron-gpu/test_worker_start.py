#!/usr/bin/env python3
"""Compile the selected runtime closures and worker identity logic in isolation."""
import argparse
from pathlib import Path
import subprocess
import tempfile


def check(source, rustc='rustc'):
    root = Path(source)/'crates/metal2vulkan-runtime/src'
    create = (root/'device/create.rs').read_text()
    device = (root/'device/mod.rs').read_text()
    assert 'worker_start: options.worker_start.clone(),' in create
    assert 'worker_start: None,' in (root/'device/adopt.rs').read_text()
    assert 'worker_start: None,' in create
    assert 'Completion::start_with_worker(' in device and 'Scheduler::start_with_worker(' in device
    compare = create[create.index('let same_worker = match'):create.index('let same = same_worker')]
    def closure(name):
        text = (root/name).read_text()
        i = text.index('exit_guard::spawn_user_interactive(', text.index('fn start_with_worker('))
        start = text.index('move || {', i)
        stop = text.index('},', text.index('setup();', start))
        return text[start:stop+1]
    body = r"""
use std::sync::{Arc,atomic::{AtomicUsize,Ordering}};
use std::thread;
type Worker = Arc<dyn Fn() + Send + Sync>;
#[derive(Default,Clone)]
struct Options { worker_start: Option<Worker> }
fn same(a:&Options, b:&Options) -> bool {
    let worker_start = &a.worker_start;
    COMPARE
    same_worker
}
thread_local! {static CALLS:std::cell::Cell<usize> = const { std::cell::Cell::new(0) };}
fn run(expected:&usize) { CALLS.with(|n|assert_eq!(n.get(), *expected)); }
fn wait_for_queue(watch:&usize,queue:usize) {assert!(queue<4);run(watch);}
fn exercise(opts:Options, expected:usize) {
    let shared=expected;
    let worker_start=opts.worker_start;
    let mut tasks=vec![];
    for queue in 0..4 {
        let watch=expected;
        let worker_start=worker_start.clone();
        tasks.push(thread::spawn(WAITER));
    }
    tasks.push(thread::spawn(SCHEDULER));
    for t in tasks {t.join().unwrap();}
}
fn main(){
    let a=Options::default();
    let total=Arc::new(AtomicUsize::new(0));
    let count=total.clone();
    let b=Options{worker_start:Some(Arc::new(move||{
        CALLS.with(|n|n.set(n.get()+1));
        count.fetch_add(1,Ordering::Relaxed);
    }))};
    assert!(same(&a,&Options::default()) && same(&b,&b.clone()));
    assert!(!same(&a,&b) && !same(&b,&a));
    assert!(!same(&b,&Options{worker_start:Some(Arc::new(||{}))}));
    exercise(a,0);exercise(b,1);
    assert_eq!(total.load(Ordering::Relaxed),5);
}
""".replace('COMPARE', compare).replace('WAITER',closure('command_buffer/completion.rs')).replace(
        'SCHEDULER',closure('scheduler/mod.rs'))
    with tempfile.TemporaryDirectory() as directory:
        src = Path(directory)/'worker.rs'
        src.write_text(body)
        exe = src.with_suffix('')
        subprocess.run([rustc, '--edition', '2024', '-D', 'warnings', src, '-o', exe], check=True)
        subprocess.run([exe], check=True, timeout=10)
    print('PASS: per-thread runtime setup before first work, callback identity and default path')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--rustc', default='rustc')
    cli = parser.parse_args()
    check(cli.source, cli.rustc)
