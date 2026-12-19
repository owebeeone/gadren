#include <Python.h>
#include "engine.h"
#include "platform.h"
#include "sink.h"
#include <mutex>

namespace {
struct Native : gadren::WireTraits {
    using Source = gadren::Platform<Native>;

    static void wait_until(std::condition_variable &changed, std::unique_lock<std::mutex> &lock,
                           Clock::time_point deadline, const bool &closed) {
        changed.wait_until(lock, deadline, [&] { return closed; });
    }
};

struct Session {
    std::mutex mutex;
    gadren::Engine<Native> engine;

    explicit Session(std::string epoch) : engine(std::move(epoch)) {}
};

struct AllowThreads {
    PyThreadState *state = PyEval_SaveThread();

    ~AllowThreads() {
        PyEval_RestoreThread(state);
    }
};

constexpr auto tag = "gadren.collector";

Session *resolve(PyObject *obj) {
    return static_cast<Session *>(PyCapsule_GetPointer(obj, tag));
}

void destroy(PyObject *obj) {
    delete resolve(obj);
}

PyObject *create(PyObject *, PyObject *args) {
    const char *epoch = nullptr;
    if (!PyArg_ParseTuple(args, "s", &epoch)) {
        return nullptr;
    }
    try {
        auto session = std::make_unique<Session>(epoch);
        auto *result = PyCapsule_New(session.get(), tag, destroy);
        if (result) {
            session.release();
        }
        return result;
    } catch (...) {
        return PyErr_NoMemory();
    }
}

PyObject *collect(PyObject *obj, std::optional<Native::Interval> interval,
                  Native::Capacity capacity = Native::default_capacity) {
    auto *session = resolve(obj);
    if (!session) {
        return nullptr;
    }
    try {
        std::unique_lock lock(session->mutex, std::try_to_lock);
        if (!lock) {
            throw std::runtime_error("capture already active");
        }
        std::vector<unsigned char> bytes;
        {
            AllowThreads release;
            if (interval) {
                Native::Source::binary_output();
                gadren::Output<Native> sink;
                session->engine.stream(*interval, sink, capacity);
            } else {
                bytes = session->engine.sample().encoded_bytes();
            }
        }
        return PyBytes_FromStringAndSize(reinterpret_cast<const char *>(bytes.data()),
                                         static_cast<Py_ssize_t>(bytes.size()));
    } catch (const std::exception &e) {
        PyErr_SetString(PyExc_OSError, e.what());
    } catch (...) {
        PyErr_SetString(PyExc_OSError, "capture failed");
    }
    return nullptr;
}

PyObject *sample(PyObject *, PyObject *obj) {
    return collect(obj, std::nullopt);
}

PyObject *stream(PyObject *, PyObject *args) {
    PyObject *obj = nullptr;
    int milliseconds = 0;
    auto capacity = Native::default_capacity;
    if (!PyArg_ParseTuple(args, "Oi|i", &obj, &milliseconds, &capacity.value)) {
        return nullptr;
    }
    return collect(obj, Native::Interval{milliseconds}, capacity);
}

PyMethodDef methods[] = {{"create", create, METH_VARARGS, nullptr},
                         {"sample", sample, METH_O, nullptr},
                         {"stream", stream, METH_VARARGS, nullptr},
                         {nullptr, nullptr, 0, nullptr}};
PyModuleDef module = {PyModuleDef_HEAD_INIT, "_capture", nullptr, -1, methods};
} // namespace

PyMODINIT_FUNC PyInit__capture() {
    return PyModule_Create(&module);
}
