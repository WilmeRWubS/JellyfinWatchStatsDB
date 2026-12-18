> [!IMPORTANT]
> Jellyfin database structure is changed, not up to date with latest versions but who cares.

# 🎬 Jellyfin Watch Stats DB

A Python script that reads what users watched in Jellyfin, using data from `jellyfin.db` and `library.db`.  
It fetches movie and series info from TMDb and saves everything to CSV and HTML reports.

---

## 🔧 What it does

- Reads users from `jellyfin.db`
- Reads watch history from `library.db`
- Detects both **movies and TV episodes**
- Uses IMDb keys to get info from TMDb
- Tracks what was **fully watched** and what is **still being watched**
- Exports all results to:
  - `watch_report.csv`
  - `currently_watching.csv`
  - `watch_report.html`
  - `currently_watching.html`

---

## ✅ Requirements

- Python 3  
- Your own TMDb API key get [here](https://www.themoviedb.org/settings/api)
- Files: `jellyfin.db` and `library.db` from your Jellyfin server, copy to working dir

---

## 🚀 How to use

1. Put the script, `jellyfin.db` and `library.db` in the same folder  
2. Open the script and set your TMDb API key at the top  
3. Run it:

```
python jellyfin_watch_stats.py
```

After that, the CSV and HTML files will be created in the same folder.

---

## ⚙️ Settings

You can change these at the top of the script:

```
TMDB_API_KEY       # Your TMDb API key
JELLYFIN_DB        # Path to your Jellyfin users DB file
LIBRARY_DB         # Path to your watch history DB
FILTER_USER_ID     # Only show one user
LIMIT_PERCENT      # Process only part of the data
```

---

## 🧠 How episodes are handled

If the key looks like `tt1234567001002`, that means:  
- IMDb ID: `tt1234567`  
- Season 1, Episode 2  

The script detects:
- Which episodes were played  
- If someone is still watching an episode  
- If episodes were played too close together (Saw this in database and means its not actually watched)

---

## ❗ Notes

- Only items with IMDb keys are included 
- The script skips duplicate or overlapping episode watches  
- Time is shown in normal format, for example 1:32 or 23:45, uses playbacktickposition

---

## 🛠 Maybe I will work on this later

- CLI arguments 
- tkinter gui perhaps 
- Better looking html

---

## 📊 Example HTML output

> *Note: Some data has been modified for privacy reasons.*  

### 📺 Watched & Watching

| Status   | Preview |
|----------|---------|
| ✅ Watched  | <img src="https://github.com/user-attachments/assets/7361c8e0-6591-4dbe-bbc0-b8aae649d59f" width="600" height="100" alt="Watched" /> |
| 👀 Watching | <img src="https://github.com/user-attachments/assets/13c4c8a4-0cdb-4338-acdd-54918a7afb61" width="600" height="100" alt="Watching" /> |

---
