import unittest
from unittest.mock import patch
import commission_forward as f


class Tests(unittest.TestCase):
    def test_forward_delegates_to_single_owner(self):
        with patch.object(f,'run',return_value={'passed':True}) as run:
            self.assertTrue(f.test_forward()['passed'])
        run.assert_called_once_with(direction='forward',duration_ms=300,battery_only=False)

    def test_preflight_is_passive_battery_check_only(self):
        with patch.object(f,'run') as run:f.test_forward(preflight_only=True)
        run.assert_called_once_with(direction='forward',duration_ms=300,battery_only=True)


if __name__=='__main__':unittest.main()
