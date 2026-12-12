import tempfile
import unittest
from serial_ownership import Ownership

class Tests(unittest.TestCase):
    def test_exclusion_and_release(self):
        with tempfile.TemporaryDirectory() as root:
            a=Ownership(root+'/lock');b=Ownership(root+'/lock')
            try:
                a.acquire(0)
                with self.assertRaises(TimeoutError):b.acquire(0)
                a.release();b.acquire(0)
            finally:a.release();b.release()

if __name__=='__main__':unittest.main()
