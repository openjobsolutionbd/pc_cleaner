# PC Cleaner — প্রজেক্ট প্রেক্ষাপট

**v1.7.1:** ক্লিন চলার সময় এখন দেখা যায় কাজ হচ্ছে — Quick Clean-এ চলমান বার, ফাইল গোনা ও এখনকার ফাইলের নাম; Junk Cleanup-এর লগে মোছা ফাইলের তালিকা।

> এই ফাইলটা নতুন চ্যাটে zip আপলোড করলে দ্রুত প্রজেক্ট বোঝার জন্য। পুরনো কাজের ডিটেইল লগ রাখা হয় না — শুধু বর্তমান অবস্থা।

## প্রজেক্ট কী

Windows-এর জন্য একটা Junk cleanup + সিস্টেম মেইনটেন্যান্স Python/tkinter GUI অ্যাপ (নাম: **PC Cleaner**, বর্তমান ভার্সন **v1.7.1**), `.exe`-এ বিল্ড হয়। ব্যবহারকারী কোডিং জানেন না, মোবাইল থেকে কাজ করেন — তাই যেকোনো পরিবর্তন সবসময় স্পষ্ট বাংলা ব্যাখ্যাসহ, অ্যাপ্রুভাল নিয়ে করতে হবে।

**মূল উদ্দেশ্য (ব্যবহারকারীর নিজের ভাষায়, স্পষ্টভাবে বলা হয়েছে):** পিসিতে নিয়মিত জমে থাকা জাংক ফাইল ক্লিন রাখা, শাটডাউনের সময় এটা অটোমেটিক হওয়া, ব্রাউজার যেন স্মুথ ও দ্রুত থাকে সেজন্য ব্রাউজারে জমা ময়লা পরিষ্কার করা, আর সবচেয়ে গুরুত্বপূর্ণ — **এমন কোনো ফাইল কখনো ডিলিট না হওয়া যেটা কম্পিউটার চালাতে সমস্যা করে**। যেকোনো নতুন ফিচার বিবেচনা করার সময় এই চারটা লক্ষ্যের সাথে মেলে কিনা যাচাই করা উচিত — বিশেষ করে নিরাপত্তার শর্তটা (নিচের হার্ড গ্যারান্টি লিস্ট) কখনো শিথিল করা যাবে না, এমনকি স্পিড বা কনভিনিয়েন্সের জন্যও না।

**UI ডিজাইন নীতি (স্পষ্টভাবে বলা হয়েছে):** অ্যাপটা যেন হিজিবিজি/অপশনে ভরপুর না হয়ে দেখতে ক্লিন থাকে — অপশন কম থাকবে, যাতে কাজের ফোকাস থেকে মনোযোগ না কাড়ে। তাই নতুন ফিচার যোগ করার সময় প্রথমে দেখতে হবে এটা কি existing ক্যাটাগরি/বাটনের ভেতরেই (লজিক আরও ভালো করে) সমাধান করা যায়, নাকি সত্যিই নতুন বাটন/চেকবক্স দরকার — নতুন UI element যোগ করা শেষ অপশন হওয়া উচিত, প্রথম না।

**৪টা ট্যাব:** Quick Clean, Junk Cleanup, Browser & Network, Startup Manager।

**নিরাপত্তার হার্ড গ্যারান্টি (কখনো ভাঙা যাবে না):** Password কখনো ছোঁয়া হয় না, Cookies কখনো মোছা হয় না, root ফোল্ডার কখনো ডিলিট হয় না, Startup Manager-এর disable সবসময় reversible, অ্যাপ কখনো নেটওয়ার্কে কিছু পাঠায় না (সম্পূর্ণ অফলাইন)।

> **নতুন কাজ শুরুর আগে `ROADMAP.md` পড়ুন** — মালিকের সব চাওয়া, প্রোডাক্ট সিদ্ধান্ত (বড় পরিসরে ফ্রি বিতরণ, বাংলা/ইংরেজি, ডিপ ক্লিন, আপডেটার ইত্যাদি) ও ধাপ-পরিকল্পনা সেখানে আছে।

## ফাইল কাঠামো

| ফাইল | কাজ |
|---|---|
| `pc_cleaner.py` | মেইন GUI, Theme/styling, `__version__`। ৪টা ট্যাব: Quick Clean, Junk Cleanup, Browser & Network, Startup Manager |
| `cleaner_core.py` | Junk file ক্লিনআপ লজিক |
| `browser_core.py` | ব্রাউজার হিস্ট্রি/ক্যাশ ক্লিনআপ |
| `system_tools.py` | Disk analyzer, empty folder finder, icon cache, drive helpers, root/critical-folder protection (v1.5.9 থেকে `is_protected_root` আসল সংজ্ঞা `cleaner_core.py`-তে, এখানে re-export) — **GUI ট্যাব v1.4.0-এ সরানো হয়েছে, মডিউল ও টেস্ট রয়ে গেছে** (header-এর ফ্রি-স্পেস pill এখনো এটা ব্যবহার করে) |
| `startup_manager.py` | Startup প্রোগ্রাম চালু/বন্ধ (registry backup key: `PCCleanerBackup`) — Startup Manager ট্যাবে |
| `history_log.py` | ক্লিনআপ লগ (ডেটা ফোল্ডার: `%LOCALAPPDATA%\PCCleaner`) — এখনো প্রতিটা ক্লিনআপে লেখা হয়, শুধু দেখার UI নেই |
| `i18n.py` | সব দৃশ্যমান লেখা বাংলা/ইংরেজিতে (`t()`, `cat_name()`, `cat_desc()`); ডিফল্ট ভাষা `DEFAULT_LANG` |
| `settings.py` | ভাষার পছন্দের স্থানীয় ফাইল (`%LOCALAPPDATA%\\PCCleaner\\settings.json`) |
| `diagnostics.py` | ডায়াগনস্টিক রিপোর্ট তৈরি (`generate()`, `scrub()`); স্থানীয় ফাইল, নেটওয়ার্ক নেই |
| `error_log.py` | এরর লগ (`error_log.json`) — এখনো প্রতিটা এররে লেখা হয়, শুধু দেখার UI নেই |
| `test_*.py` | প্রতিটা মডিউলের ইউনিট/ইন্টিগ্রেশন টেস্ট (২৮০টা, GUI-সহ) |
| `Start_Here.bat` / `build_exe.bat` / `run_tests.bat` | লঞ্চার / .exe বিল্ড (`PCCleaner.exe`, `--onedir`) / টেস্ট রানার |
| `lint.bat` / `pyproject.toml` | ঐচ্ছিক dev-টুল: Ruff (lint) + mypy (type check) — অ্যাপে বান্ডেল হয় না, শুধু ডেভেলপমেন্টে ব্যবহার হয়

## যাচাইয়ের পদ্ধতি

এই sandbox-এ `apt-get install python3-tk xvfb` করে `xvfb-run -a python3 -m unittest discover -p "test_*.py"` দিয়ে সব ২৮০টা টেস্ট (GUI-সহ) বাস্তবে চালিয়ে যাচাই করা যায়; GUI ভিজুয়াল যাচাইয়ের জন্য headless স্ক্রিনশটও নেওয়া যায়। কোড শুধু পড়ে অনুমান না করে সবসময় বাস্তবে চালিয়ে যাচাই করা হয়। CI (GitHub Actions) একই কাজ করে — `python3-tk` + `xvfb` ইনস্টল করে, `unittest discover` চালায়; Ruff হার্ড-ব্লকিং, mypy শুধু তথ্যের জন্য।

**ফলাফল যাচাইয়ের নিয়ম (একবার ভুল হয়েছিল):** টেস্ট চালিয়ে শুধু আউটপুটে কোনো লেখা গুনে সিদ্ধান্ত নেওয়া যাবে না। প্রতিবার তিনটা জিনিস দেখতে হবে — **exit code, `Ran N tests` লাইন, আর `OK`/`FAILED`**। প্রসেস ক্র্যাশ করলে (exit 134, `Tcl_AsyncDelete`) `Ran` লাইনই থাকে না। ফ্ল্যাকি বা সময়-নির্ভর সমস্যা হলে পুরো স্যুট কমপক্ষে ৮ বার চালিয়ে দেখুন, আর আগে মূল কোডের বেসলাইনও মাপুন।

**GUI টেস্টের টিয়ারডাউন নিয়ম (`test_integration_gui.py`):** `app.shutdown()` → `_wait_for_worker_threads()` → `root.destroy()` → `_release_tk_objects(self)`। কারণ Tk ভেরিয়েবল/উইজেট রেফারেন্স-চক্রে থাকে; ব্যাকগ্রাউন্ড থ্রেডে Python-এর গার্বেজ কালেক্টর সেগুলো মুছলে `main thread is not in main loop` বার্তা আসে, আর সবচেয়ে খারাপ ক্ষেত্রে পুরো টেস্ট প্রসেস ক্র্যাশ করে। (শুধু `app.category_vars.clear()` বা শুধু থ্রেড `join` যথেষ্ট প্রমাণিত হয়নি — দুটোই চেষ্টা করে দেখা হয়েছে, ক্র্যাশ বেড়েছিল।) অ্যাপের কোডে এর কোনো ফিক্স লাগেনি; শুধু টেস্টে।

## নিরাপত্তা গ্যারান্টি — কোথায় কীভাবে বাস্তবায়িত

পাঁচটা হার্ড গ্যারান্টির প্রতিটার পেছনে নির্দিষ্ট কোড ও টেস্ট আছে। এগুলো ছোঁয়ার আগে সংশ্লিষ্ট টেস্ট পড়ুন।

- **Password/Cookies কখনো ছোঁয়া হয় না:** `browser_core.py` শুধু `History` ফাইল খোলে (একটা অস্থায়ী কপিতে কাজ করে, তারপর বসায়); `Cookies`/`Login Data` কখনো খোলে না — `test_browser_core.py` ফাইলের বাইট পর্যন্ত মিলিয়ে দেখে। হিস্ট্রি মোছার পর মূল ফোল্ডারের পুরনো `-wal`/`-shm` ফাইলও মোছা হয় (নইলে SQLite সেগুলো replay করে মোছা হিস্ট্রি ফিরিয়ে আনত), `PRAGMA secure_delete=ON` + best-effort `VACUUM` দিয়ে মোছা URL ফাইলের ভেতরেও থাকে না।
- **root/critical ফোল্ডার কখনো মোছা হয় না:** `is_protected_root()`/`is_drive_root()`-এর আসল সংজ্ঞা `cleaner_core.py`-তে (`system_tools` re-export করে)। আসল মোছার ইঞ্জিন `delete_dir_contents()` শুরুতেই এমন পথ প্রত্যাখ্যান করে (`summary["refused"]`); Quick Clean/Junk Cleanup ব্যবহারকারীকে স্পষ্ট বার্তা দেয় ও ওই ক্যাটাগরিকে "cleaned" গণ্য করে না। `delete_empty_folders` প্রতিটা পথ মোছার ঠিক আগে আবার যাচাই করে (double-validation)। `TEMP` RAM-ডিস্ক রুট হলে বাদ পড়ে + বার্তা; headless `--auto-clean`-এ নীরবে বাদ। **নতুন ক্যাটাগরি = নতুন মোছার পথ** — তাই Quick Clean-এ নতুন safe ক্যাটাগরি যোগ করার আগে গার্ডসহ আলাদা রিভিউ লাগে।
- **মোছার আচরণ:** symlink/junction কখনো অনুসরণ বা মোছা হয় না; locked ফাইল স্কিপ হয় কিন্তু বাকি সব মোছা চলে (সাবফোল্ডারের ভেতরেও); read-only ফাইলে শুধু write-bit যোগ করে একবার আবার চেষ্টা হয়; `file_filter` থাকলে (Thumbnail Cache) স্ক্যানের সাইজও ফিল্টার মেনে গোনা হয়, যাতে স্ক্রিনের সংখ্যা আসল ক্লিনের সাথে মেলে। Recycle Bin খালি হয়েছে কিনা HRESULT দেখে নয়, কল-পরবর্তী সাইজ `== 0` দেখে যাচাই হয়।
- **Startup Manager-এর disable সবসময় reversible:** রেজিস্ট্রি মান `Software\PCCleanerBackup\DisabledRun`-এ, শর্টকাট `Disabled (PCCleaner)` সাবফোল্ডারে সরে। গন্তব্যে **ভিন্ন** কিছু থাকলে কিছু না বদলে `False` + লগ (নীরব ওভাররাইট নেই); **হুবহু এক** থাকলে সরানো চলে। কপি সফল কিন্তু মুছতে ব্যর্থ হলে কপি rollback হয় — একই আইটেম দুবার দেখানো ঠেকাতে।
- **অফলাইন:** `test_no_network_guarantee.py` প্রতিটা `.py` ফাইল `ast` দিয়ে পড়ে network লাইব্রেরি ইম্পোর্ট ধরে। (ROADMAP-এ ভবিষ্যতে এর রূপ বদলানোর পরিকল্পনা আছে — সেটা ইচ্ছাকৃতভাবে, মালিকের অনুমোদনে।)
- **একসাথে লেখা:** `history_log.py` ও `error_log.py` `file_lock.py`-এর exclusive lock + `"a+"` মোডে read-modify-write করে, যাতে GUI আর আলাদা প্রসেস কাছাকাছি সময়ে লিখলেও কোনো এন্ট্রি হারায় না।

## Junk Cleanup ক্যাটাগরি ও নিরাপত্তা ব্যাজ

প্রতিটা ক্যাটাগরিতে `"badge"` আছে — `"safe"` বা `"caution"`। **Quick Clean শুধু `safe` ক্যাটাগরি ছোঁয়,** `caution` কখনো না।

- **safe + ডিফল্টে checked:** User Temp, Windows Temp, Chrome Cache, Chrome Beta Cache, Firefox Cache, Edge Cache, Thumbnail Cache, Windows Internet Cache, Error Reports, System Error Reports (Admin), Recycle Bin
- **caution + ডিফল্টে unchecked:** Crash Dumps, Prefetch, Graphics Shader Cache (Quick Clean-এ কখনো আসে না — রোজ মুছলে গেম রোজ ধীরে লোড হতো; শুধু ক্যাশ ফোল্ডার, `NVIDIA`/`AMD` মা-ফোল্ডার কখনো না)
- Windows Update Old Files ও Delivery Optimization সরানো হয়েছে (এই মেশিনে Windows Update স্থায়ীভাবে বন্ধ — `disable_windows_update.bat/.reg`)।
- Chrome/Edge Cache ক্যাটাগরির `"paths"` ডাইনামিক (`cleaner_core._chromium_cache_paths()`): সব প্রোফাইল (শুধু Default নয়) × Cache, Code Cache, GPUCache, DawnCache, Service Worker ফোল্ডার — UI-তে নতুন বাটন ছাড়াই।
- Chrome Beta Cache: একই `_chromium_cache_paths()` (ব্রাউজারের নাম "Chrome Beta"; `browser_core` এখন `Google\Chrome Beta\User Data` চেনে)। Firefox Cache: `_firefox_cache_paths()` — শুধু *লোকাল* প্রোফাইলের `cache2`/`startupCache`/`thumbnails`; Roaming মূল প্রোফাইল কখনো না (বুকমার্ক/পাসওয়ার্ড/কুকি সেখানে); Microsoft Store সংস্করণ সমর্থিত; symlink/junction অনুসরণ নেই। মালিক শুধু Chrome, Chrome Beta ও Firefox ব্যবহার করেন।
- Quick Clean-এর রান history-তে `mode: "quick"` হিসেবে লগ হয়। `_quick_clean_done`-এ history-সেভ ব্যর্থতার সতর্কতা ও "কত খালি হলো" বার্তা একসাথে দেখানো হয় (একবার একটা অন্যটাকে ঢেকে দিচ্ছিল — টেস্ট আছে)।

## স্থায়ী ডিজাইন-শিক্ষা (বারবার কাজে লাগে)

1. **আগে reproduce, তারপর ফিক্স, তারপর যাচাই।** প্রতিটা বাগ আসল Python দিয়ে দেখিয়ে নেওয়া হয়; নতুন টেস্ট ফিক্স ছাড়া চালালে ফেল করতে হবে।
2. **ব্যাকগ্রাউন্ড থ্রেড কখনো Tk ছোঁয় না।** সব UI আপডেট `self._ui(func, *args)` কিউ দিয়ে; `_poll_queue()` পরের `after()` বসায় `finally`-তে, যাতে একটা ব্যর্থ কলব্যাকে সব UI আপডেট চিরতরে বন্ধ না হয়। প্রতিটা ওয়ার্কার `_run_safely()`-তে মোড়ানো; GUI কলব্যাকের ত্রুটি `report_callback_exception` ধরে।
3. **Windows-only ইম্পোর্ট গার্ড করা:** `winreg` ঐচ্ছিক (`_HAS_WINREG` + `is_windows()`), নইলে Linux CI-তে `pc_cleaner` ইম্পোর্টই ক্র্যাশ করে। Windows API-তে `ctypes` কলে explicit `argtypes`/`restype` ও রিটার্ন-মান চেক।
4. **নতুন UI element শেষ অপশন।** আগে দেখুন বিদ্যমান ক্যাটাগরি/বাটনের লজিক ভালো করে সমস্যা মেটে কিনা।
5. **`.exe` বিল্ড `--onedir --noupx`** — single-file বা UPX-সংকুচিত PyInstaller exe অ্যান্টিভাইরাসের false-positive ঝুঁকি বাড়ায়। সাইন-না-করা exe প্রথমবার Defender সতর্কতা দেখাতে পারে।
6. **Lint:** `ruff check .` হার্ড-ব্লকিং CI-তে; `E731` (`log = lambda…`) ও `SIM105` ইচ্ছাকৃত idiom, কারণসহ `pyproject.toml`-এ ignore করা। mypy শুধু তথ্যের জন্য।
7. **টেস্ট-জাত ফাইল ট্র্যাক করা যাবে না:** `.coverage`, `__pycache__`, `*.log`, `history.json`, `error_log.json` — সবই `.gitignore`-এ।
8. **মোছার ফাংশন রিরাইট করলে** বিদ্যমান সব নিরাপত্তা-টেস্ট অপরিবর্তিত রেখে যাচাই করুন (v1.4.3-এ `os.scandir`-এ বদলানোর সময় এভাবেই হয়েছে)।

## ডায়াগনস্টিক রিপোর্ট ও ভাষা (v1.6.x)

- **রিপোর্ট ব্যবহার (Claude-এর জন্য):** মালিক রিপোর্ট ফাইল পাঠালে আগে "Junk categories" সারণির স্ক্যান-সময় (কোনটা ধীর), তারপর "Startup programs" (ভারী স্টার্টআপ), "System" (RAM কম/ডিস্ক প্রায় ভরা), "Recent errors" দেখুন। ইউজারনেম/হোম ফোল্ডার/কম্পিউটারের নাম মুছে ফেলা হয় (`diagnostics.scrub()`), আর ত্রুটির বার্তা ও ট্রেসব্যাকের ত্রুটি-লাইন থেকে সব ফাইল-পথ `<path>` করা হয় (`_redact_paths()`, v1.6.2) — তাই ব্যবহারকারীর ফাইলের নাম রিপোর্টে যায় না, কিন্তু ত্রুটির ধরন/কোড ও অ্যাপের সোর্স ফাইলের নাম থাকে। নেটওয়ার্কে কিছু যায় না। প্রতিটা সেকশন আলাদা `try` — একটা ব্যর্থ হলে বাকিগুলো ঠিক। সীমা: RAM/আপটাইম Windows `ctypes` দিয়ে (Linux-এ যাচাই হয়নি); SSD/HDD ধরন নেই।
- **ভাষা:** `i18n.py` (`t()`, `cat_name()`, `cat_desc()`), `settings.py` (পছন্দ-ফাইল), হেডারে বাটন যা পুরো স্ক্রিন আবার বানায়; চলমান কাজ থাকলে (`_active_jobs`) বদল আটকে যায়। **ডিফল্ট ভাষা English** (`i18n.DEFAULT_LANG`)।

## খোলা ঝুঁকি ও বাকি কাজ

- **বাংলা রেন্ডারিং (সবচেয়ে বড় খোলা ঝুঁকি):** Tkinter বাংলা যুক্তাক্ষর/ই-কার সবসময় ঠিক সাজায় না (Linux স্ক্রিনশটে ভুল দেখা গেছে, **Windows-এ যাচাই হয়নি**)। মালিক Windows-এ বাংলা স্ক্রিনশট পাঠালে ঠিক থাকলে `DEFAULT_LANG` বাংলা করা হবে (+ একটা টেস্ট); না হলে ভিন্ন GUI টুলকিট বিবেচ্য।
- core মডিউলের কিছু লগ লাইন এখনো শুধু ইংরেজিতে।
- পেন্ডিং সুপারিশ (v1.5.9 রিভিউ): (১) mypy-তে `platform = win32` (ত্রুটি ৮০ → ৪৯, informational থাকুক); (২) Windows CI পরীক্ষামূলক, non-blocking — `tests.yml` বদলাতে `workflow` অনুমতিসহ টোকেন লাগে; (৩) Quick Clean-এ নতুন safe ক্যাটাগরি — গার্ডের পরে, আলাদা রিভিউসহ; (৪) গতি বাড়ানো — আগে মাপতে হবে। **ইচ্ছাকৃতভাবে বাদ:** কভারেজ % বাড়ানো, ডকুমেন্টেশন পুনর্গঠন।
- **ব্যবহারকারীর জন্য সতর্কতা:** v1.5.0-এ Shutdown Auto-Clean সরানো হয়েছে। কেউ আগে চালু করে থাকলে Windows-এ Group Policy শাটডাউন স্ক্রিপ্ট বা Task Scheduler-এর `PC_Cleaner_ShutdownClean` টাস্ক থেকে যাবে, নতুন ভার্সনে অ্যাপ থেকে বন্ধ করা যায় না — হাতে সরাতে হবে। Fast Startup সেটা অ্যাপ বন্ধ করেছিল; নিজে আবার চালু করা যাবে।

## পরিচিত সীমাবদ্ধতা
- প্রথমবার চালাতে Windows-এ Python ইনস্টল থাকা আবশ্যক (bundled exe নেই)
- Administrator ছাড়া চালালে কিছু ক্যাটাগরি (Windows Temp, System Error Reports, Crash Dumps, Prefetch) স্কিপ হয় — অ্যাপ নিজেই জানায় ও "Restart as Administrator" বাটন দেয়
- এই Linux sandbox-এ `vista` ttk থিম নেই (Windows-only) — শুধু `clam` ফলব্যাক ভিজুয়ালি যাচাই করা যায়

## ইতিহাস কোথায়

এই ফাইল শুধু বর্তমান অবস্থা রাখে। ভার্সন-ধরে বিবরণ `README.md`-তে (v1.4.0–v1.7.0)। v1.4.3 (পারফরম্যান্স) ও v1.4.5 (লিন্ট/বাগ হান্ট)-সহ আগের সম্পূর্ণ লম্বা `PROGRESS.md` গিট হিস্ট্রিতে আছে: `git show cc32d43:PROGRESS.md`।
