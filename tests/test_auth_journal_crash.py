import os, subprocess, sys, tempfile, unittest
from pathlib import Path
from agent.auth_operation_state import claim, load_operation, transition
from agent.operation_lock import deployment_lock

@unittest.skipUnless(os.name == 'posix', 'POSIX process test')
class JournalCrashTest(unittest.TestCase):
    def test_abrupt_exit_releases_lock_and_preserves_phase(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp)/'state.db'
            lock = Path(str(db)+'.lock')
            child = """import os,sys,time; from pathlib import Path; from agent.operation_lock import deployment_lock; from agent.auth_operation_state import claim,transition; p=Path(sys.argv[1]);
with deployment_lock(Path(str(p)+'.lock')):
 claim(p,1,1,network_id='a'*64,previous_id='b'*64,candidate_image_id='sha256:'+'c'*64)
 transition(p,1,1,'planned','stopping')
 transition(p,1,1,'stopping','starting')
 print('READY',flush=True)
 time.sleep(60)
"""
            proc = subprocess.Popen([sys.executable,'-c',child,str(db)],stdout=subprocess.PIPE,text=True)
            try:
                self.assertEqual(proc.stdout.readline().strip(),'READY')
                with self.assertRaises(BlockingIOError):
                    with deployment_lock(lock):
                        self.fail('Concurrent lock acquired')
                proc.kill()
                proc.wait(timeout=10)
                self.assertLess(proc.returncode,0)
                with deployment_lock(lock):
                    self.assertEqual(load_operation(db,1,1)['phase'],'starting')
                    with self.assertRaises(Exception):
                        claim(db,1,1,network_id='a'*64,previous_id='b'*64,candidate_image_id='sha256:'+'c'*64)
                    transition(db,1,1,'starting','recovering')
                    transition(db,1,1,'recovering','recovered')
                self.assertEqual(load_operation(db,1,1)['phase'],'recovered')
            finally:
                if proc.poll() is None:
                    proc.kill(); proc.wait(timeout=10)
                proc.stdout.close()
