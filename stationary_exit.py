"""Stop-post fallback: zero wheels then power-down, never Start or wake."""
from stationary_safe import Session

if __name__=='__main__':
    # Only attached to this stationary service. Never used as a general reset.
    session=Session();session.entered=True
    session.close()
    print('Stationary cleanup: Roomba power-down command sent; polling stopped',flush=True)
