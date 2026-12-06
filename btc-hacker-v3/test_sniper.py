import unittest
from sniper import validate_signal
class Tests(unittest.TestCase):
    def test_cases(self):
        base=dict(direction='BUY',entry=100,stop=99,target=102,actionable=True,confirmed=True,confidence='high',setup='sweep')
        for patch,expected in [({},True),({'direction':'SELL','stop':101,'target':98},True),({'target':100.5},False),({'confirmed':False},False),({'confidence':'low'},False),({'stop':101},False),({'entry':float('nan')},False),({'setup':None},False)]:
            self.assertEqual(validate_signal(dict(base,**patch))['actionable'],expected)
if __name__=='__main__': unittest.main()
