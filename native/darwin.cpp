// One OS sweep per tick. This entire translation unit is selected by CMake.
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <libproc.h>
#include <mach/mach.h>
#include <mach/mach_time.h>
#include <sys/resource.h>
#include <sys/sysctl.h>
#include <algorithm>
#include <memory>
#include <cerrno>
#include <csignal>
#include <cstring>
#include <vector>

namespace {
using U64 = unsigned long long;

struct Reading {
    int pid;
    U64 birth;
    long long cpu_ns = -1;
    long long rss = -1;
    int threads = -1;
    char name[64] = {};
    unsigned int uid = 0;
    cpu_type_t arch = 0;
    long long idle_wakeups = -1;
    long long disk_read = -1;
    long long disk_written = -1;
    int ppid = 0;
    int pgid = 0;
    bool follow = false;
};

U64 birth(const proc_bsdinfo &info) {
    return info.pbi_start_tvsec * 1000000ULL + info.pbi_start_tvusec;
}

int sweep(std::vector<Reading> &rows) {
    int mib[] = {CTL_KERN, KERN_PROC, KERN_PROC_ALL, 0};
    // A size-only query also walks the kernel process list. Reuse the
    // allocation and grow on ENOMEM. Never publish an incomplete sweep.
    thread_local std::vector<kinfo_proc> procs(1024);
    size_t bytes;
    for (;;) {
        bytes = procs.size() * sizeof(kinfo_proc);
        if (sysctl(mib, 4, procs.data(), &bytes, nullptr, 0) == 0) {
            break;
        }
        if (errno != ENOMEM || procs.size() >= 1048576) {
            return errno;
        }
        procs.resize(procs.size() * 2);
    }
    if (!bytes || bytes % sizeof(kinfo_proc)) {
        return EIO;
    }
    mach_timebase_info_data_t scale{};
    if (mach_timebase_info(&scale) != KERN_SUCCESS || !scale.denom) {
        return EIO;
    }
    rows.reserve(bytes / sizeof(kinfo_proc));
    for (size_t i = 0; i < bytes / sizeof(kinfo_proc); ++i) {
        const auto &p = procs[i].kp_proc;
        Reading row{p.p_pid, static_cast<U64>(p.p_starttime.tv_sec) * 1000000ULL +
                                p.p_starttime.tv_usec};
        memcpy(row.name, p.p_comm, sizeof(p.p_comm));
        row.uid = procs[i].kp_eproc.e_ucred.cr_uid;
        row.ppid = procs[i].kp_eproc.e_ppid;
        row.pgid = procs[i].kp_eproc.e_pgid;
        // Validate the PID's lifetime after both additional reads. A denied
        // counter stays unavailable, independently of CPU and RSS.
        proc_archinfo arch{};
        const bool has_arch = proc_pidinfo(row.pid, PROC_PIDARCHINFO, 0, &arch,
                                           sizeof(arch)) == sizeof(arch);
        rusage_info_v2 usage{};
        const bool has_usage = proc_pid_rusage(row.pid, RUSAGE_INFO_V2,
            reinterpret_cast<rusage_info_t *>(&usage)) == 0;
        proc_taskallinfo info{};
        if (proc_pidinfo(row.pid, PROC_PIDTASKALLINFO, 0, &info, sizeof(info)) == sizeof(info) &&
            birth(info.pbsd) == row.birth && row.birth != 0) {
            row.uid = info.pbsd.pbi_uid;
            if (has_arch) {
                row.arch = arch.p_cputype;
            }
            if (has_usage) {
                row.idle_wakeups = static_cast<long long>(usage.ri_pkg_idle_wkups);
                row.disk_read = static_cast<long long>(usage.ri_diskio_bytesread);
                row.disk_written = static_cast<long long>(usage.ri_diskio_byteswritten);
            }
            const auto &t = info.ptinfo;
            row.cpu_ns = static_cast<long long>(
                static_cast<long double>(t.pti_total_user + t.pti_total_system) *
                scale.numer / scale.denom);
            row.rss = t.pti_resident_size;
            row.threads = t.pti_threadnum;
            if (info.pbsd.pbi_name[0]) {
                memset(row.name, 0, sizeof(row.name));
                memcpy(row.name, info.pbsd.pbi_name, sizeof(info.pbsd.pbi_name));
            }
        }
        rows.push_back(row);
    }
    return 0;
}

using Readings = std::vector<Reading>;
constexpr char Capsule[] = "gadren.DarwinInventory";

void destroy_inventory(PyObject *capsule) {
    delete static_cast<Readings *>(PyCapsule_GetPointer(capsule, Capsule));
}

// Compare two complete sweeps while the GIL is released. Always deliver
// a second reading after a start or CPU change to establish idle CPU.
int compare(Readings &rows, const Readings &old, int slot,
            std::vector<size_t> &emit, std::vector<int> &gone) {
    std::sort(rows.begin(), rows.end(), [](const Reading &a, const Reading &b) {
        return a.pid < b.pid;
    });
    auto it = old.begin();
    for (size_t i = 0; i < rows.size(); ++i) {
        auto &r = rows[i];
        if (i && rows[i - 1].pid == r.pid) {
            return EIO;
        }
        while (it != old.end() && it->pid < r.pid) {
            gone.push_back(it++->pid);
        }
        if (it == old.end() || it->pid != r.pid) {
            r.follow = r.cpu_ns >= 0;
            emit.push_back(i);
            continue;
        }
        const bool reset = !r.birth || r.birth != it->birth || r.cpu_ns != it->cpu_ns;
        r.follow = reset && r.cpu_ns >= 0;
        if (reset || it->follow || r.rss != it->rss || r.threads != it->threads ||
            r.ppid != it->ppid || r.pgid != it->pgid ||
            r.disk_read != it->disk_read || r.disk_written != it->disk_written ||
            r.uid != it->uid || r.arch != it->arch || r.idle_wakeups != it->idle_wakeups ||
            r.pid % 120 == slot || strcmp(r.name, it->name) != 0) {
            emit.push_back(i);
        }
        ++it;
    }
    while (it != old.end()) {
        gone.push_back(it++->pid);
    }
    return 0;
}

PyObject *sample(PyObject *, PyObject *args) {
    PyObject *previous = nullptr;
    int slot = -1;
    if (!PyArg_ParseTuple(args, "Oi", &previous, &slot)) {
        return nullptr;
    }
    const Readings empty;
    const auto *old = previous == Py_None ? &empty :
        static_cast<const Readings *>(PyCapsule_GetPointer(previous, Capsule));
    if (!old) {
        return nullptr;
    }
    std::unique_ptr<Readings> rows;
    std::vector<size_t> emit;
    std::vector<int> gone;
    int error = 0;
    Py_BEGIN_ALLOW_THREADS
    try {
        rows = std::make_unique<Readings>();
        error = sweep(*rows);
        if (!error) {
            error = compare(*rows, *old, slot, emit, gone);
        }
    } catch (...) {
        error = ENOMEM;
    }
    Py_END_ALLOW_THREADS
    if (error) {
        errno = error;
        return PyErr_SetFromErrno(PyExc_OSError);
    }
    PyObject *changed = PyList_New(emit.size());
    if (!changed) {
        return nullptr;
    }
    Py_ssize_t index = 0;
    for (auto i : emit) {
        const auto &row = (*rows)[i];
        const char *kind = nullptr;
        if (row.arch == CPU_TYPE_ARM64 || row.arch == CPU_TYPE_ARM) {
            kind = "Apple";
        } else if (row.arch == CPU_TYPE_X86_64 || row.arch == CPU_TYPE_X86) {
            kind = "Intel";
        }
        PyObject *item = Py_BuildValue("(iKLLiyOIzLOLLOii)", row.pid, row.birth,
                                      row.cpu_ns, row.rss, row.threads, row.name,
                                      Py_None, row.uid, kind, row.idle_wakeups,
                                      Py_None, row.disk_read, row.disk_written,
                                      Py_None, row.ppid, row.pgid);
        if (!item || PyList_SetItem(changed, index++, item) < 0) {
            Py_DECREF(changed);
            return nullptr;
        }
    }
    PyObject *removed = PyList_New(gone.size());
    if (!removed) {
        Py_DECREF(changed);
        return nullptr;
    }
    index = 0;
    for (int pid : gone) {
        PyObject *item = PyLong_FromLong(pid);
        if (!item || PyList_SetItem(removed, index++, item) < 0) {
            Py_DECREF(removed);
            Py_DECREF(changed);
            return nullptr;
        }
    }
    PyObject *state = PyCapsule_New(rows.get(), Capsule, destroy_inventory);
    if (!state) {
        Py_DECREF(removed);
        Py_DECREF(changed);
        return nullptr;
    }
    rows.release();
    return Py_BuildValue("(NNN)", state, changed, removed);
}

// Resolve a task identity before checking birth. The kernel verifies the
// token, including pidversion, at signal delivery. Never fall back to kill().
PyObject *target(PyObject *, PyObject *args) {
    int pid, sig;
    U64 expected;
    if (!PyArg_ParseTuple(args, "iKi", &pid, &expected, &sig)) {
        return nullptr;
    }
    if (pid <= 1 || pid == getpid() || !expected || (sig != SIGTERM && sig != SIGKILL)) {
        return PyErr_Format(PyExc_ValueError, "invalid target");
    }
    mach_port_t task = MACH_PORT_NULL;
    if (task_name_for_pid(mach_task_self(), pid, &task) != KERN_SUCCESS) {
        return PyErr_Format(PyExc_PermissionError, "cannot bind target");
    }
    audit_token_t token{};
    mach_msg_type_number_t count = TASK_AUDIT_TOKEN_COUNT;
    auto result = task_info(task, TASK_AUDIT_TOKEN, reinterpret_cast<task_info_t>(&token), &count);
    mach_port_deallocate(mach_task_self(), task);
    proc_bsdinfo info{};
    if (result != KERN_SUCCESS || count != TASK_AUDIT_TOKEN_COUNT ||
        proc_pidinfo(pid, PROC_PIDTBSDINFO, 0, &info, sizeof(info)) != sizeof(info) ||
        birth(info) != expected) {
        return PyErr_Format(PyExc_ProcessLookupError, "unverified or stale target");
    }
    if (proc_signal_with_audittoken(&token, sig) != 0) {
        return PyErr_SetFromErrno(PyExc_OSError);
    }
    Py_RETURN_NONE;
}

PyObject *boot_id(PyObject *, PyObject *) {
    char identifier[64] = {};
    size_t bytes = sizeof(identifier);
    if (sysctlbyname("kern.bootsessionuuid", identifier, &bytes, nullptr, 0) < 0 ||
        bytes == 0 || bytes >= sizeof(identifier)) {
        return PyErr_Format(PyExc_OSError, "cannot read boot identity");
    }
    return PyUnicode_FromString(identifier);
}

PyMethodDef methods[] = {
    {"boot_id", boot_id, METH_NOARGS, nullptr},
    {"sample", sample, METH_VARARGS, nullptr},
    {"signal_target", target, METH_VARARGS, nullptr},
    {nullptr, nullptr, 0, nullptr}
};
PyModuleDef module = {PyModuleDef_HEAD_INIT, "_darwin", nullptr, -1, methods};
}

PyMODINIT_FUNC PyInit__darwin() {
    return PyModule_Create(&module);
}
