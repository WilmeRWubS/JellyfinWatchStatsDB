import sqlite3
import os
import re
import requests
import pandas as pd
import random
from collections import defaultdict
from tqdm import tqdm
from datetime import datetime, timedelta

# === Configuration ===
JELLYFIN_DB = "jellyfin.db"
LIBRARY_DB = "library.db"
TMDB_API_KEY = "REDACTED"
LIMIT_PERCENT = 100
FILTER_USER_ID = 2  # Do "" if you want list of all users              

# === Functions ===
def fetch_users(jellyfin_path):
    print("🔍 Fetching users from jellyfin.db...")
    conn = sqlite3.connect(jellyfin_path)
    cursor = conn.cursor()
    cursor.execute("SELECT InternalId, Username FROM Users")
    users = {int(row[0]): row[1] for row in cursor.fetchall()}
    conn.close()
    print(f"✅ {len(users)} users found.")
    return users

def fetch_watch_data(library_path):
    print("🔍 Fetching watch data from library.db...")
    conn = sqlite3.connect(library_path)
    cursor = conn.cursor()
    # Modified query to include items with playback position > 0 (currently watching)
    cursor.execute("""
        SELECT key, userId, played, playCount, lastPlayedDate, playbackPositionTicks 
        FROM UserDatas 
        WHERE played = 1 OR (playbackPositionTicks IS NOT NULL AND playbackPositionTicks > 0)
    """)
    rows = cursor.fetchall()
    conn.close()
    print(f"✅ {len(rows)} watch entries found.")
    return rows

def is_imdb_id(key):
    # Supports both normal IMDb IDs and extended series IDs
    return re.match(r"tt\d{6,}", key)

def parse_extended_imdb_id(key):
    """
    Parses extended IMDb IDs for series.
    Example: tt11640018003005 -> imdb_id: tt11640018, season: 3, episode: 5
    """
    if len(key) > 9:  # Normal IMDb ID is usually 9-10 characters (tt + 7-8 digits)
        # Try to match pattern tt[digits][season][episode]
        match = re.match(r"(tt\d{6,})(\d{3})(\d{3})", key)
        if match:
            imdb_id = match.group(1)
            season = int(match.group(2))
            episode = int(match.group(3))
            return {
                "imdb_id": imdb_id,
                "season": season,
                "episode": episode,
                "is_episode": True
            }
    
    # Normal IMDb ID
    return {
        "imdb_id": key,
        "season": None,
        "episode": None,
        "is_episode": False
    }

def get_tmdb_info(imdb_id, season=None, episode=None):
    url = f"https://api.themoviedb.org/3/find/{imdb_id}"
    params = {
        "api_key": TMDB_API_KEY,
        "external_source": "imdb_id"
    }
    response = requests.get(url, params=params)
    if response.status_code != 200:
        return {"title": "Unknown", "year": "?", "episode_title": None}
    
    data = response.json()
    
    # For movies
    if data.get('movie_results'):
        item = data['movie_results'][0]
        # Use original_title if available, otherwise title
        title = item.get("original_title") or item.get("title", "Unknown")
        return {
            "title": title,
            "year": (item.get("release_date") or "?")[:4],
            "episode_title": None
        }
    
    # For series
    if data.get('tv_results'):
        item = data['tv_results'][0]
        # Use original_name if available, otherwise name
        title = item.get("original_name") or item.get("name", "Unknown")
        base_info = {
            "title": title,
            "year": (item.get("first_air_date") or "?")[:4],
            "episode_title": None
        }
        
        # If we have season and episode, try to get episode info
        if season is not None and episode is not None:
            tv_id = item.get('id')
            if tv_id:
                episode_info = get_episode_info(tv_id, season, episode)
                if episode_info:
                    base_info["episode_title"] = episode_info
        
        return base_info
    
    return {"title": "Unknown", "year": "?", "episode_title": None}

def get_episode_info(tv_id, season, episode):
    """Gets episode information from TMDb"""
    url = f"https://api.themoviedb.org/3/tv/{tv_id}/season/{season}/episode/{episode}"
    params = {"api_key": TMDB_API_KEY}
    
    try:
        response = requests.get(url, params=params)
        if response.status_code == 200:
            episode_data = response.json()
            return episode_data.get("name", f"S{season:02d}E{episode:02d}")
    except:
        pass
    
    return f"S{season:02d}E{episode:02d}"

def should_skip_episode(play_count, playback_position_ticks, is_episode, last_played_date, 
                       series_episodes_cache=None, series_key=None, user_id=None, 
                       min_time_gap_minutes=5):
    """
    Determines if an episode should be skipped.
    Skip if: Episode is too close to another episode (within min_time_gap_minutes)
    """
    if not is_episode:
        return False  # Don't skip movies
    
    # Only time-based filtering: skip if episode too close to other episodes
    if (series_episodes_cache is not None and series_key is not None and 
        user_id is not None and last_played_date is not None):
        
        try:
            current_time = datetime.fromisoformat(last_played_date.replace('Z', '+00:00'))
            
            # Check if there are other episodes from same series within time threshold
            cache_key = (user_id, series_key)
            if cache_key in series_episodes_cache:
                for other_episode_time in series_episodes_cache[cache_key]:
                    time_diff = abs((current_time - other_episode_time).total_seconds())
                    if 0 < time_diff <= (min_time_gap_minutes * 60):  # Convert minutes to seconds
                        return True
            
            # Add current episode to cache
            if cache_key not in series_episodes_cache:
                series_episodes_cache[cache_key] = []
            series_episodes_cache[cache_key].append(current_time)
            
        except (ValueError, TypeError):
            # If date parsing fails, don't skip
            pass
    
    return False

def show_available_users(users):
    """Shows all available users with their IDs"""
    print("\n📋 Available users:")
    for user_id, username in users.items():
        print(f"   ID {user_id}: {username}")
    print()

def compile_user_watch_data(jellyfin_path, library_path):
    users = fetch_users(jellyfin_path)
    watch_data = fetch_watch_data(library_path)

    # Filter out only tt-keys
    tt_watch_data = [entry for entry in watch_data if is_imdb_id(entry[0])]
    
    # Show available users as help
    if FILTER_USER_ID is None:
        show_available_users(users)
    
    if FILTER_USER_ID is not None:
        original_count = len(tt_watch_data)
        tt_watch_data = [entry for entry in tt_watch_data if entry[1] == FILTER_USER_ID]
        filtered_count = len(tt_watch_data)
        if filtered_count == 0:
            print(f"❌ No data found for user ID {FILTER_USER_ID}")
            show_available_users(users)
            return defaultdict(list), defaultdict(list)  # Return both watch summary and currently watching
        else:
            username = users.get(FILTER_USER_ID, f"UnknownUser({FILTER_USER_ID})")
            print(f"👤 Filter active: only user {username} (ID: {FILTER_USER_ID}) - {filtered_count}/{original_count} items")
    
    if LIMIT_PERCENT < 100 and FILTER_USER_ID is None:
        original_count = len(tt_watch_data)
        sample_count = max(1, int(original_count * (LIMIT_PERCENT / 100)))
        tt_watch_data = random.sample(tt_watch_data, sample_count)
        print(f"⚠️ Test mode: {sample_count}/{original_count} items ({LIMIT_PERCENT}%) selected.")
    
    print(f"🎞️ {len(tt_watch_data)} IMDb-keys found.")

    user_watch_summary = defaultdict(list)
    user_currently_watching = defaultdict(list)  # New: Currently watching section
    user_series_episodes = defaultdict(lambda: defaultdict(list))  # user -> series -> episodes
    user_series_in_progress = defaultdict(lambda: defaultdict(list))  # New: Track episodes with playback position
    imdb_cache = {}
    series_episodes_cache = {}  # Cache for episode times per series per user

    print("⬇️ Getting metadata from TMDb (with progress)...")
    for key, user_id, played, play_count, last_played, playback_position_ticks in tqdm(tt_watch_data):
        username = users.get(user_id, f"UnknownUser({user_id})")
        
        # Parse the extended IMDb ID
        parsed = parse_extended_imdb_id(key)
        
        # Check if this item has positive playback position (currently watching)
        has_playback_position = playback_position_ticks is not None and playback_position_ticks > 0
        
        # Skip episodes according to new rules (including time-based filtering)
        # But don't skip if it has playback position (currently watching)
        if (not has_playback_position and 
            should_skip_episode(play_count, playback_position_ticks, parsed["is_episode"], 
                              last_played, series_episodes_cache, parsed["imdb_id"], user_id)):
            continue
        
        cache_key = parsed["imdb_id"]  # Cache based on series IMDb ID
        
        if cache_key not in imdb_cache:
            imdb_cache[cache_key] = get_tmdb_info(parsed["imdb_id"])
        
        meta = imdb_cache[cache_key]
        
        if parsed["is_episode"]:
            # For series: collect episodes per user per series
            user_key = (user_id, username)
            series_key = parsed["imdb_id"]
            
            episode_data = {
                "season": parsed["season"],
                "episode": parsed["episode"],
                "play_count": play_count,
                "last_played": last_played,
                "full_key": key,
                "playback_position_ticks": playback_position_ticks
            }
            
            user_series_episodes[user_key][series_key].append(episode_data)
            
            # Track episodes with playback position separately
            if has_playback_position:
                user_series_in_progress[user_key][series_key].append(episode_data)
        else:
            # For movies: add directly
            film_data = {
                "imdb_id": parsed["imdb_id"],
                "full_key": key,
                "title": meta["title"],
                "year": meta["year"],
                "season": None,
                "episode": None,
                "is_episode": False,
                "play_count": play_count,
                "last_played": last_played,
                "episode_range": None,
                "playback_position_ticks": playback_position_ticks
            }
            
            user_watch_summary[(user_id, username)].append(film_data)
            
            # Add to currently watching if it has playback position
            if has_playback_position:
                user_currently_watching[(user_id, username)].append(film_data.copy())

    # Process series data: find first and last episode per series per user
    print("📺 Processing series data...")
    for user_key, series_dict in user_series_episodes.items():
        for series_imdb_id, episodes in series_dict.items():
            if not episodes:
                continue
                
            # Sort episodes by season and episode
            episodes.sort(key=lambda x: (x["season"], x["episode"]))
            
            first_episode = episodes[0]
            last_episode = episodes[-1]
            total_episodes = len(episodes)
            total_play_count = sum(ep["play_count"] for ep in episodes)
            
            meta = imdb_cache[series_imdb_id]
            
            # Determine episode range string
            if first_episode["season"] == last_episode["season"] and first_episode["episode"] == last_episode["episode"]:
                # Only one episode
                episode_range = f"S{first_episode['season']:02d}E{first_episode['episode']:02d}"
            elif first_episode["season"] == last_episode["season"]:
                # Same season
                episode_range = f"S{first_episode['season']:02d}E{first_episode['episode']:02d}-E{last_episode['episode']:02d}"
            else:
                # Different seasons
                episode_range = f"S{first_episode['season']:02d}E{first_episode['episode']:02d} - S{last_episode['season']:02d}E{last_episode['episode']:02d}"
            
            display_title = f"{meta['title']} ({episode_range})"
            
            user_watch_summary[user_key].append({
                "imdb_id": series_imdb_id,
                "full_key": f"{series_imdb_id}_series",
                "title": display_title,
                "year": meta["year"],
                "season": None,  # For series we show range
                "episode": None,
                "is_episode": True,
                "play_count": total_play_count,
                "last_played": last_episode["last_played"],
                "episode_range": episode_range,
                "total_episodes": total_episodes,
                "playback_position_ticks": None
            })

    # Process currently watching series
    print("📺 Processing currently watching series...")
    for user_key, series_dict in user_series_in_progress.items():
        for series_imdb_id, episodes_with_progress in series_dict.items():
            if not episodes_with_progress:
                continue
            
            # Get all episodes for this series (including those without progress)
            all_episodes = user_series_episodes[user_key][series_imdb_id]
            all_episodes.sort(key=lambda x: (x["season"], x["episode"]))
            
            # Find the latest episode (by season/episode number)
            latest_episode = all_episodes[-1]
            
            # Check if any episode with progress is the latest episode
            for episode_with_progress in episodes_with_progress:
                if (episode_with_progress["season"] == latest_episode["season"] and 
                    episode_with_progress["episode"] == latest_episode["episode"]):
                    
                    meta = imdb_cache[series_imdb_id]
                    episode_title = f"S{episode_with_progress['season']:02d}E{episode_with_progress['episode']:02d}"
                    display_title = f"{meta['title']} - {episode_title}"
                    
                    user_currently_watching[user_key].append({
                        "imdb_id": series_imdb_id,
                        "full_key": episode_with_progress["full_key"],
                        "title": display_title,
                        "year": meta["year"],
                        "season": episode_with_progress["season"],
                        "episode": episode_with_progress["episode"],
                        "is_episode": True,
                        "play_count": episode_with_progress["play_count"],
                        "last_played": episode_with_progress["last_played"],
                        "episode_range": episode_title,
                        "playback_position_ticks": episode_with_progress["playback_position_ticks"]
                    })
                    break  # Only add once per series

    print("✅ All metadata retrieved.")
    return user_watch_summary, user_currently_watching

def ticks_to_minutes_seconds(ticks):
    """Convert .NET ticks to readable time (H:MM:SS or MM:SS)"""
    if ticks is None or ticks == 0:
        return "0:00"
    
    total_seconds = ticks / 10_000_000
    hours = int(total_seconds // 3600)
    minutes = int((total_seconds % 3600) // 60)
    seconds = int(total_seconds % 60)
    
    if hours > 0:
        return f"{hours}:{minutes:02d}:{seconds:02d}"
    else:
        return f"{minutes}:{seconds:02d}"

def export_to_csv(summary, currently_watching, filename="watch_report.csv", currently_watching_filename="currently_watching.csv"):
    print(f"💾 Exporting to CSV: {filename}")
    rows = []
    for user, items in summary.items():
        for item in items:
            # Format the date to just YYYY-MM-DD
            formatted_date = ""
            if item["last_played"]:
                try:
                    # Parse the ISO date and extract just the date part
                    date_part = item["last_played"].split('T')[0] if 'T' in item["last_played"] else item["last_played"].split(' ')[0]
                    formatted_date = date_part
                except:
                    formatted_date = item["last_played"]
            
            row = {
                "User": user[1],  # Username
                "IMDb ID": item["imdb_id"],
                "Title": item["title"],
                "Year": item["year"],
                "Type": "Series" if item["is_episode"] else "Movie",
                "Last Watched": formatted_date
            }
            
            # Add episode info for series
            if item["is_episode"] and item.get("episode_range"):
                row["Episode Range"] = item["episode_range"]
            else:
                row["Episode Range"] = ""
            
            rows.append(row)
    
    df = pd.DataFrame(rows)
    df.to_csv(filename, index=False)
    
    # Export currently watching
    print(f"💾 Exporting currently watching to CSV: {currently_watching_filename}")
    currently_watching_rows = []
    for user, items in currently_watching.items():
        for item in items:
            # Format the date to just YYYY-MM-DD
            formatted_date = ""
            if item["last_played"]:
                try:
                    date_part = item["last_played"].split('T')[0] if 'T' in item["last_played"] else item["last_played"].split(' ')[0]
                    formatted_date = date_part
                except:
                    formatted_date = item["last_played"]
            
            row = {
                "User": user[1],  # Username
                "IMDb ID": item["imdb_id"],
                "Title": item["title"],
                "Year": item["year"],
                "Type": "Series" if item["is_episode"] else "Movie",
                "Last Watched": formatted_date,
                "Playback Position": ticks_to_minutes_seconds(item.get("playback_position_ticks", 0))
            }
            
            if item["is_episode"]:
                row["Episode"] = f"S{item['season']:02d}E{item['episode']:02d}"
            else:
                row["Episode"] = ""
            
            currently_watching_rows.append(row)
    
    if currently_watching_rows:
        df_watching = pd.DataFrame(currently_watching_rows)
        df_watching.to_csv(currently_watching_filename, index=False)
    else:
        print("ℹ️ No currently watching items found.")

def export_to_html(summary, currently_watching, filename="watch_report.html", currently_watching_filename="currently_watching.html"):
    print(f"💾 Exporting to HTML: {filename}")
    rows = []
    for user, items in summary.items():
        for item in items:
            # Format the date to just YYYY-MM-DD
            formatted_date = ""
            if item["last_played"]:
                try:
                    date_part = item["last_played"].split('T')[0] if 'T' in item["last_played"] else item["last_played"].split(' ')[0]
                    formatted_date = date_part
                except:
                    formatted_date = item["last_played"]
            
            row = {
                "User": user[1],  # Username
                "IMDb ID": item["imdb_id"],
                "Title": item["title"],
                "Year": item["year"],
                "Type": "Series" if item["is_episode"] else "Movie",
                "Last Watched": formatted_date
            }
            
            # Add episode info for series
            if item["is_episode"] and item.get("episode_range"):
                row["Episode Range"] = item["episode_range"]
            else:
                row["Episode Range"] = ""
            
            rows.append(row)
    
    df = pd.DataFrame(rows)
    df.to_html(filename, index=False)
    
    # Export currently watching
    print(f"💾 Exporting currently watching to HTML: {currently_watching_filename}")
    currently_watching_rows = []
    for user, items in currently_watching.items():
        for item in items:
            # Format the date to just YYYY-MM-DD
            formatted_date = ""
            if item["last_played"]:
                try:
                    date_part = item["last_played"].split('T')[0] if 'T' in item["last_played"] else item["last_played"].split(' ')[0]
                    formatted_date = date_part
                except:
                    formatted_date = item["last_played"]
            
            row = {
                "User": user[1],  # Username
                "IMDb ID": item["imdb_id"],
                "Title": item["title"],
                "Year": item["year"],
                "Type": "Series" if item["is_episode"] else "Movie",
                "Last Watched": formatted_date,
                "Playback Position": ticks_to_minutes_seconds(item.get("playback_position_ticks", 0))
            }
            
            if item["is_episode"]:
                row["Episode"] = f"S{item['season']:02d}E{item['episode']:02d}"
            else:
                row["Episode"] = ""
            
            currently_watching_rows.append(row)
    
    if currently_watching_rows:
        df_watching = pd.DataFrame(currently_watching_rows)
        df_watching.to_html(currently_watching_filename, index=False)
    else:
        print("ℹ️ No currently watching items found.")

# === Main ===
if __name__ == "__main__":
    if not os.path.exists(JELLYFIN_DB) or not os.path.exists(LIBRARY_DB):
        print("❌ jellyfin.db or library.db not found.")
    elif TMDB_API_KEY == "YOUR_TMDB_API_KEY":
        print("❌ Add your own TMDb API key at the top of the script.")
    else:
        print("🚀 Starting processing...")
        watch_summary, currently_watching = compile_user_watch_data(JELLYFIN_DB, LIBRARY_DB)
        export_to_csv(watch_summary, currently_watching)
        export_to_html(watch_summary, currently_watching)
        print("🏁 Done! Reports saved as 'watch_report.csv', 'currently_watching.csv', 'watch_report.html', and 'currently_watching.html'")