// sysinfo — Read-only information about the computer and environment. (ChemQL standard library)

[[[
def _si_env(name, default=None):
    """Value of an environment variable, or default."""
    import os
    if not isinstance(name, str) or not name:
        raise ValueError("name must be a non-empty text.")
    return os.environ.get(name, default)

def _si_cwd():
    """The current working directory."""
    import os
    return os.getcwd()

def _si_home():
    """The user's home directory."""
    import os
    return os.path.expanduser("~")

def _si_platform():
    """Operating system name such as linux, darwin, or win32."""
    import sys
    return sys.platform

def _si_os_name():
    """Operating system description, e.g. Linux 6.5."""
    import platform
    return platform.system() + " " + platform.release()

def _si_machine():
    """CPU architecture such as x86_64 or arm64."""
    import platform
    return platform.machine()

def _si_cpu_count():
    """Number of logical processors."""
    import os
    return os.cpu_count()

def _si_hostname():
    """The computer's network name."""
    import socket
    return socket.gethostname()

def _si_username():
    """The current user's login name."""
    import getpass
    return getpass.getuser()

def _si_python_version():
    """Version of the Python interpreter running ChemQL."""
    import platform
    return platform.python_version()
]]]

public func env{name, default?}
    return _si_env(name, default)
endfunc

public func cwd{}
    return _si_cwd()
endfunc

public func home{}
    return _si_home()
endfunc

public func platform{}
    return _si_platform()
endfunc

public func os_name{}
    return _si_os_name()
endfunc

public func machine{}
    return _si_machine()
endfunc

public func cpu_count{}
    return _si_cpu_count()
endfunc

public func hostname{}
    return _si_hostname()
endfunc

public func username{}
    return _si_username()
endfunc

public func python_version{}
    return _si_python_version()
endfunc
