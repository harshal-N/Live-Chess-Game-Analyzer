"""PyInstaller runtime workaround for torch._numpy._ufuncs NameError.

This application uses PyTorch for ordinary YOLO inference and does not use
TorchDynamo / torch.compile.  In some PyInstaller-frozen builds, importing
TorchDynamo pulls in torch._numpy._ufuncs and fails with:
    NameError: name 'name' is not defined
Install a permissive no-op torch._dynamo module before the application starts,
so optional compiler-only code paths stay disabled while normal inference
continues to use the real torch and torchvision packages.
"""

import sys
import types
from importlib.machinery import ModuleSpec


class _NoopResult:
    """Falsey callable/decorator/context-manager for optional Dynamo APIs."""

    __slots__ = ()

    def __call__(self, fn=None, *args, **kwargs):
        return fn

    def __bool__(self):
        return False

    def __iter__(self):
        return iter(())

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False


_NOOP_RESULT = _NoopResult()


def _noop_callable(*args, **kwargs):
    # Supports both @torch._dynamo.some_decorator and
    # @torch._dynamo.some_decorator(...).
    if len(args) == 1 and callable(args[0]) and not kwargs:
        return args[0]
    return _NOOP_RESULT


class _NoopDynamoModule(types.ModuleType):
    def __getattr__(self, attr_name):
        if attr_name.startswith("__") and attr_name.endswith("__"):
            raise AttributeError(attr_name)
        return _noop_callable


class _DynamoChildLoader:
    def create_module(self, spec):
        return _NoopDynamoModule(spec.name)

    def exec_module(self, module):
        # Mark child stubs as packages so nested imports also resolve.
        module.__path__ = []


class _DynamoChildFinder:
    def find_spec(self, fullname, path=None, target=None):
        if not fullname.startswith("torch._dynamo."):
            return None
        return ModuleSpec(fullname, _DynamoChildLoader(), is_package=True)


# Pre-register the parent package without importing torch at hook time.
_dynamo_stub = _NoopDynamoModule("torch._dynamo")
_dynamo_stub.__path__ = []
_config_stub = _NoopDynamoModule("torch._dynamo.config")
_config_stub.__path__ = []
_dynamo_stub.config = _config_stub
sys.modules["torch._dynamo"] = _dynamo_stub
sys.modules["torch._dynamo.config"] = _config_stub
sys.meta_path.insert(0, _DynamoChildFinder())

# Runtime hooks run before the app entry point. If a prior hook has already
# imported torch, expose the stub as its package attribute too.
_torch_module = sys.modules.get("torch")
if _torch_module is not None:
    _torch_module._dynamo = _dynamo_stub
