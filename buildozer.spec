[app]

# (str) Title of your application
title = Voice Studio

# (str) Package name
package.name = voicestudio

# (str) Package domain (needed for android/ios packaging)
package.domain = org.example.voicestudio

# (str) Source code where the main.py live
source.dir = .

# (list) Source files to include (let empty to include all the files)
source.include_exts = py,png,jpg,kv,atlas

# (list) List of directory to exclude (let empty to not exclude anything)
source.exclude_dirs = tests, bin, venv, .git, .github, .buildozer

# (str) Application versioning (method 1)
version = 0.2.0

# (list) Application requirements
# comma separated e.g. requirements = sqlite3,kivy
requirements = python3,kivy,android,pyjnius,openssl,certifi,idna,aiohttp,multidict,yarl==1.9.4,frozenlist,aiosignal,async-timeout,attrs,charset-normalizer==2.1.1,tabulate,typing-extensions,edge-tts

# (str) Presplash of the application
#presplash.filename = %(source.dir)s/data/presplash.png

# (str) Icon of the application
#icon.filename = %(source.dir)s/data/icon.png

# (str) Supported orientations (one of landscape, sensorLandscape, portrait or all)
orientation = portrait

# (bool) Indicate if the application should be fullscreen or not
fullscreen = 0

# (list) Permissions
android.permissions = INTERNET,RECORD_AUDIO,WRITE_EXTERNAL_STORAGE,READ_EXTERNAL_STORAGE,QUERY_ALL_PACKAGES

# (int) Target Android API, should be as high as possible.
android.api = 34

# (int) Minimum API your APK / AAB will support.
android.minapi = 24

# (int) Android NDK version to use
android.ndk = 25b

# (str) Android build-tools version to use
android.build_tools_version = 34.0.0

# (bool) Agree to the Android SDK License
android.accept_sdk_license = True

# (str) The Android arch to build for, choices: armeabi-v7a, arm64-v8a, x86, x86_64
android.archs = arm64-v8a, armeabi-v7a

# (str) Release artifact format: apk or aab
android.release_artifact = apk

# Python for android (p4a) specific
p4a.branch = v2024.01.21

# (str) Keystore settings (filled automatically by GitHub Actions workflow from Secrets)
# android.keystore =
# android.keyalias = android_release
# android.keystore_password =
# android.keyalias_password =

[buildozer]

# (int) Log level (0 = error only, 1 = info, 2 = debug (with command output))
log_level = 2

# (int) Display warning if buildozer is run as root (0 = no, 1 = yes)
warn_on_root = 1
