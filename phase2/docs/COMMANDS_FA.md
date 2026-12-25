# راهنمای اجرای پروژه در ویندوز

دستورها را در PowerShell اجرا کنید. رمز PostgreSQL را فقط در اعلان خود برنامه وارد کنید و آن را در دستورها، فایل‌ها یا گیت قرار ندهید. مسیر PostgreSQL زیر مربوط به نسخه ۱۷ است؛ در صورت تفاوت نسخه، مسیر را تغییر دهید.

## ۱. محیط مجازی

در پوشه اصلی پروژه، کنار پوشه `phase2`:

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r phase2\requirements.txt
cd phase2
```

## ۲. دریافت و تبدیل داده

داده CSV اصلاح‌شده همراه پروژه است و برای بازسازی به اجرای مجدد کرالر نیاز ندارید. برای جمع‌آوری تازه، نخست شرایط سایت و robots.txt را بررسی کنید. این دستورها اطلاعات عمومی فهرست، جزئیات، سرفصل و یک صفحه دیدگاه را دریافت می‌کنند؛ `batch_raw` باید تازه یا خالی باشد. در اجرای مجدد، برای ادامه از `--resume` استفاده کنید.

```powershell
..\.venv\Scripts\python.exe crawler/fetch.py catalog --max-pages 2
..\.venv\Scripts\python.exe crawler/public_sample.py --limit 150 --review-pages 1 --out data/batch_raw
..\.venv\Scripts\python.exe crawler/transform.py --raw data/batch_raw --out data/real
```

تبدیل، فایل‌های `data/real` را بازنویسی می‌کند. اطلاعات خام در گیت و بسته تحویل نیست. برای ادامه جمع‌آوری قبلی همان دستور دوم را با `--resume` اجرا کنید. مسیر قدیمی `fetch.py all` برای سایت واقعی تأیید نشده است.

## ۳. ساخت پایگاه داده تازه

برای حفظ پایگاه قبلی، از نام جدید استفاده کنید. اگر این نام وجود دارد نام دیگری در همه دستورهای زیر بگذارید. از داخل `phase2` اجرا کنید؛ مسیر فایل‌های CSV نسبت به همین پوشه است.

```powershell
& 'C:\Program Files\PostgreSQL\17\bin\createdb.exe' -h localhost -U postgres -W maktab_phase2_v2
& 'C:\Program Files\PostgreSQL\17\bin\psql.exe' -h localhost -U postgres -W -d maktab_phase2_v2 -v ON_ERROR_STOP=1 -f build_real.sql
```

دستور اول پایگاه خالی می‌سازد و دستور دوم ساختار، داده‌های واقعی و رکوردهای مصنوعی لازم برای دیدگاه‌ها را وارد می‌کند. این مرحله را فقط یک بار در پایگاه خالی اجرا کنید.

## ۴. تولید و ورود داده مصنوعی

```powershell
..\.venv\Scripts\python.exe generator/generate.py --dsn 'host=localhost user=postgres dbname=maktab_phase2_v2' --prompt-password --users 50 --orders 65 --seed 42
& 'C:\Program Files\PostgreSQL\17\bin\psql.exe' -h localhost -U postgres -W -d maktab_phase2_v2 -v ON_ERROR_STOP=1 -f load_synthetic.sql
```

دستور اول فایل‌های مصنوعی را تولید و دستور دوم آنها را وارد می‌کند. ورود را روی همان داده‌ها تکرار نکنید. ردیف‌های مصنوعی نشان‌دهنده خرید یا کاربر واقعی نیستند.

## ۵. تحلیل و آزمون

```powershell
& 'C:\Program Files\PostgreSQL\17\bin\psql.exe' -h localhost -U postgres -W -d maktab_phase2_v2 -v ON_ERROR_STOP=1 -f queries.sql
& 'C:\Program Files\PostgreSQL\17\bin\psql.exe' -h localhost -U postgres -W -d maktab_phase2_v2 -c 'SELECT * FROM record_counts ORDER BY table_name;'
..\.venv\Scripts\python.exe -m unittest discover -s tests -p 'test_*.py' -v
```

برای شمارش داده‌ها فقط پس از ورود داده واقعی می‌توانید دستور `SELECT` را پیش از مرحله ۴ اجرا کنید. خروجی بررسی‌های انتهای `load_synthetic.sql` باید صفر ردیف باشد.

## ۶. ساخت بسته تحویل

```powershell
..\.venv\Scripts\python.exe make_submission.py --overwrite
```

فایل `phase2_submission_draft.zip` در پوشه اصلی ساخته می‌شود. محتوا را پیش از تحویل بازبینی کنید؛ محیط مجازی، فایل‌های گیت و داده‌های مصنوعی تولیدشده نباید داخل آن باشند. از اطلاعات حساب شخصی یا لینک‌های دارای توکن نسخه عمومی تهیه نکنید.
