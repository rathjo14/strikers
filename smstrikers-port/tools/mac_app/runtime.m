#import <Foundation/Foundation.h>
#include <Python.h>

int runLab(BOOL test) {
    PyConfig config;
    PyConfig_InitIsolatedConfig(&config);
    config.site_import = 0;
    config.write_bytecode = 0;
    config.install_signal_handlers = 0;
    config.module_search_paths_set = 1;
    NSString *root = NSBundle.mainBundle.resourcePath;
    PyStatus status = PyConfig_SetBytesString(&config, &config.home, root.fileSystemRepresentation);
    for (NSString *sub in @[@"lib/python3.11", @"lib/python3.11/lib-dynload", @"packages", @"lab"]) {
        if (PyStatus_Exception(status)) break;
        NSString *path = [root stringByAppendingPathComponent:sub];
        wchar_t *name = Py_DecodeLocale(path.fileSystemRepresentation, NULL);
        if (!name) {
            PyConfig_Clear(&config);
            return 1;
        }
        status = PyWideStringList_Append(&config.module_search_paths, name);
        PyMem_RawFree(name);
    }
    if (!PyStatus_Exception(status))
        status = Py_InitializeFromConfig(&config);
    PyConfig_Clear(&config);
    if (PyStatus_Exception(status)) {
        if (status.err_msg) fprintf(stderr, "%s\n", status.err_msg);
        return 1;
    }
    PyObject *lab = PyImport_ImportModule("mac_session");
    PyObject *result = lab ? PyObject_CallMethod(lab, "start", "i", test) : NULL;
    int code = result ? (int)PyLong_AsLong(result) : 1;
    if (PyErr_Occurred()) PyErr_Print();
    Py_XDECREF(result);
    Py_XDECREF(lab);
    Py_FinalizeEx();
    return code;
}
