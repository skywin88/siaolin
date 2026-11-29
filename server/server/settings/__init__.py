import os

role = os.environ.get('SERVER_ROLE', 'all').strip().lower()

if role == 'core':
    from .core import *
elif role == 'edge':
    from .edge import *
else:
    from .all import *
