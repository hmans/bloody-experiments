import os,sys
from pathlib import Path
root=Path(__file__).resolve().parent
os.chdir(root.parent/'mesh')
sys.path.insert(0,os.getcwd())
import mesh, trials, paced, dynamic, churn
import time
def read_stats(i,j):
 for _ in range(50):
  try:return mesh.counter(i,j)
  except (ConnectionResetError,EOFError): time.sleep(.02)
 raise TimeoutError
trials.counter=read_stats
original=trials.trial
