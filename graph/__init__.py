"""A map of the reviewed repo: functions are nodes, calls are edges.

parse.py   reads source and decides which function each call points to
build.py   runs parse.py on a repo, in a child process that can be killed
rerun.py   which functions need another look, and what carries over
trace.py   from a finding to its likely cause and to what it affects
"""
