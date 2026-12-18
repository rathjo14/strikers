#import <Cocoa/Cocoa.h>
#include <Python.h>
#include <sys/stat.h>

// Finder launches this app once. Match Lab is a library in this process and
// prepares the session before the game is allowed to read it.
static NSPanel *progress;
static BOOL ready;
static NSString *const discKey = @"GameDataPath";

static void alert(NSString *title, NSString *message) {
    [NSApp activateIgnoringOtherApps:YES];
    NSAlert *box = [NSAlert new];
    box.messageText = title;
    box.informativeText = message;
    [box runModal];
}

static NSString *gameData(void) {
    NSUserDefaults *defaults = NSUserDefaults.standardUserDefaults;
    NSString *path = [defaults stringForKey:discKey];
    if (path.length && [NSFileManager.defaultManager isReadableFileAtPath:path] &&
        !(NSEvent.modifierFlags & NSEventModifierFlagOption))
        return path;

    NSOpenPanel *dialog = [NSOpenPanel openPanel];
    dialog.title = @"Set up Strikers";
    dialog.message = @"Choose your existing Strikers disc image (.iso, .gcm, .ciso or .gcz) or the extracted files folder. It will stay where it is.";
    dialog.prompt = @"Use for Strikers";
    dialog.canChooseDirectories = YES;
    dialog.canChooseFiles = YES;
    dialog.allowsMultipleSelection = NO;
    while ([dialog runModal] == NSModalResponseOK) {
        path = dialog.URL.path;
        BOOL directory = NO;
        if ([NSFileManager.defaultManager fileExistsAtPath:path isDirectory:&directory] &&
            (directory ? [path.lastPathComponent.lowercaseString isEqual:@"files"] :
                [@[@"iso", @"gcm", @"ciso", @"gcz"] containsObject:path.pathExtension.lowercaseString])) {
            [defaults setObject:path forKey:discKey];
            return path;
        }
        alert(@"Select the game disc or the files folder", @"If you opened your old Strikers folder, select the disc image inside it.");
    }
    return nil;
}

// Called by the embedded interpreter after the session file is written.
__attribute__((visibility("default"))) void StrikersLabReady(void) {
    dispatch_async(dispatch_get_main_queue(), ^{
        ready = YES;
        [progress orderOut:nil];
    });
}

static int runLab(BOOL test) {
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

static void launch(void) {
    [NSApp activateIgnoringOtherApps:YES];
    if (!getenv("STRIKERS_DATA")) {
        NSString *path = gameData();
        if (!path) exit(0);
        setenv("STRIKERS_DATA", path.fileSystemRepresentation, 1);
    }
    progress = [[NSPanel alloc] initWithContentRect:NSMakeRect(0, 0, 400, 100)
        styleMask:NSWindowStyleMaskTitled backing:NSBackingStoreBuffered defer:NO];
    progress.title = @"Strikers";
    NSTextField *label = [NSTextField wrappingLabelWithString:@"Starting Match Lab…\nIf your Mac asks, review the Keychain prompt."];
    label.frame = NSMakeRect(64, 16, 320, 62);
    [progress.contentView addSubview:label];
    NSProgressIndicator *spinner = [[NSProgressIndicator alloc] initWithFrame:NSMakeRect(19, 34, 32, 32)];
    spinner.style = NSProgressIndicatorStyleSpinning;
    [spinner startAnimation:nil];
    [progress.contentView addSubview:spinner];
    [progress center];
    [progress makeKeyAndOrderFront:nil];
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 25 * NSEC_PER_SEC), dispatch_get_main_queue(), ^{
        if (!ready) label.stringValue = @"Still starting. Check for a Keychain prompt. If none appears, quit Strikers from Activity Monitor and reopen the app.";
    });
    NSThread *worker = [[NSThread alloc] initWithBlock:^{
        @autoreleasepool {
            int code = runLab(NO);
            dispatch_async(dispatch_get_main_queue(), ^{
                [progress orderOut:nil];
                if (code == 2)
                    alert(@"Match Lab is already open", @"Quit the other copy of Strikers before opening this one.");
                else if (code == 3)
                    alert(@"Match Lab couldn’t open your saved sign-in", @"Your saved account was left in place. Unlock your login Keychain and reopen Strikers.");
                else if (code == 4) {
                    [NSUserDefaults.standardUserDefaults removeObjectForKey:discKey];
                    alert(@"The game closed unexpectedly", @"Open Strikers again to choose your game disc or extracted files folder.");
                } else if (code)
                    alert(@"Match Lab couldn’t start", @"Reopen the complete Strikers app from Applications. Your game data stays where it is.");
                exit(code);
            });
        }
    }];
    worker.stackSize = 8 * 1024 * 1024;
    [worker start];
}

int main(int argc, const char *argv[]) {
    @autoreleasepool {
        umask(0077);
        if (argc == 2 && !strcmp(argv[1], "--self-test")) return runLab(YES);
        [NSApplication sharedApplication];
        dispatch_async(dispatch_get_main_queue(), ^{ launch(); });
        [NSApp run];
    }
    return 0;
}
