import requests
from bs4 import BeautifulSoup
import json
import logging
import re
from fake_useragent import UserAgent

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)
ua = UserAgent()

def get_pga_leaderboard(tournament_id=None):
    """
    Scrapes the current golf leaderboard. 
    If a tournament_id is provided, scrapes that specific past tournament.
    Returns a list of dictionaries containing player data.
    """
    url = "https://www.espn.com/golf/leaderboard"
    if tournament_id:
        url = f"{url}/_/tournamentId/{tournament_id}"
    
    # Websites often block requests that don't look like they come from a real browser
    headers = {
        "User-Agent": ua.random,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Accept-Encoding": "gzip, deflate, br",
        "Sec-Ch-Ua": '"Not_A Brand";v="8", "Chromium";v="120", "Google Chrome";v="120"',
        "Sec-Ch-Ua-Mobile": "?0",
        "Sec-Ch-Ua-Platform": '"Windows"',
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "none",
        "Sec-Fetch-User": "?1",
        "Upgrade-Insecure-Requests": "1"
    }

    try:
        response = requests.get(url, headers=headers, timeout=10)
        response.raise_for_status()
        soup = BeautifulSoup(response.content, 'html.parser')

        # Extract Tournament Info
        tourney_info = {
            'name': 'PGA Tournament',
            'course': 'Course Info Unavailable',
            'par': '-',
            'purse': '-'
        }
        try:
            title_tag = soup.find('h1', class_=re.compile(r'headline|title', re.I))
            if title_tag:
                tourney_info['name'] = title_tag.get_text(strip=True)
            else:
                h1 = soup.find('h1')
                if h1:
                    tourney_info['name'] = h1.get_text(strip=True)
                    
            header_text = soup.get_text(separator=' ', strip=True)
            
            par_match = re.search(r'Par:?\s*(\d+)', header_text, re.IGNORECASE)
            if par_match:
                tourney_info['par'] = par_match.group(1)
                
            purse_match = re.search(r'Purse:?\s*(\$[\d\.,]+[KMBkmb]?)', header_text, re.IGNORECASE)
            if purse_match:
                tourney_info['purse'] = purse_match.group(1)
                
            course_tag = soup.find(class_=re.compile(r'Course__Location|Course__Name|Location__Detail', re.I))
            if course_tag:
                tourney_info['course'] = course_tag.get_text(separator=' ', strip=True)
        except Exception as e:
            logger.warning(f"Failed to extract tournament info: {e}")

        leaderboard = []
        
        tables = soup.find_all('table')
        left_table = None
        right_table = None
        
        player_idx_head = None
        pos_idx_head = None
        score_idx_head = None
        round_idxs_head = {'TODAY': None, 'THRU': None, 'R1': None, 'R2': None, 'R3': None, 'R4': None, 'TOT': None}
        
        for table in tables:
            header_row = table.select_one('thead tr')
            if header_row:
                headers = [h.get_text(strip=True).upper() for h in header_row.find_all(['th', 'td'])]
                
                if 'PLAYER' in headers and left_table is None:
                    left_table = table
                    player_idx_head = headers.index('PLAYER')
                    if 'POS' in headers:
                        pos_idx_head = headers.index('POS')
                        
                for col_name in ['TO PAR', 'SCORE']:
                    if col_name in headers and score_idx_head is None:
                        right_table = table
                        score_idx_head = headers.index(col_name)
                        break
                        
                for r_col in round_idxs_head.keys():
                    if r_col in headers and round_idxs_head[r_col] is None:
                        right_table = table
                        round_idxs_head[r_col] = headers.index(r_col)

        if not left_table and not right_table:
            left_table = soup
            right_table = soup
        elif left_table and not right_table:
            right_table = left_table
        elif right_table and not left_table:
            left_table = right_table

        left_rows = left_table.select('tbody tr.Table__TR') if left_table != soup else soup.select('tr.Table__TR')
        right_rows = right_table.select('tbody tr.Table__TR') if right_table != soup else soup.select('tr.Table__TR')

        def get_val(cols_list, idx):
            if idx is not None and 0 <= idx < len(cols_list):
                val = cols_list[idx].get_text(strip=True)
                return val if val else "-"
            return "-"
            
        # Discover the true position column index safely
        actual_pos_idx = None
        for row in left_rows:
            cols = row.find_all('td')
            p_idx = 0
            for idx, col in enumerate(cols):
                if col.find('a'):
                    p_idx = idx
                    break
            for idx in range(p_idx):
                val = cols[idx].get_text(strip=True)
                if re.match(r'^T?\d+', val, re.IGNORECASE):
                    actual_pos_idx = idx
                    break
            if actual_pos_idx is not None:
                break
                
        if actual_pos_idx is None:
            actual_pos_idx = pos_idx_head if pos_idx_head is not None else 0

        last_position = "-"

        for i in range(min(len(left_rows), len(right_rows))):
            l_cols = left_rows[i].find_all('td')
            r_cols = right_rows[i].find_all('td')
            
            if len(l_cols) > 0 and len(r_cols) > 0:
                player_tag = left_rows[i].select_one('a')
                if player_tag:
                    player_td = player_tag.find_parent('td')
                    
                    current_player_idx = player_idx_head
                    player_shift = 0
                    if player_td in l_cols:
                        actual_idx = l_cols.index(player_td)
                        if player_idx_head is not None:
                            player_shift = actual_idx - player_idx_head
                        current_player_idx = actual_idx
                    elif current_player_idx is None:
                        current_player_idx = 1
                        
                    right_shift = player_shift if left_table == right_table else 0
                    s_idx = score_idx_head + right_shift if score_idx_head is not None else (2 + right_shift)
                    score = get_val(r_cols, s_idx)

                    def get_r_val(col_name):
                        idx = round_idxs_head.get(col_name)
                        if idx is not None:
                            return get_val(r_cols, idx + right_shift)
                        return "-"
                        
                    r1 = get_r_val('R1')
                    r2 = get_r_val('R2')
                    r3 = get_r_val('R3')
                    r4 = get_r_val('R4')
                    tot = get_r_val('TOT')
                    thru = get_r_val('THRU')
                    today = get_r_val('TODAY')

                    position = get_val(l_cols, actual_pos_idx)
                            
                    if position == "-":
                        # Never inherit WD or DQ statuses
                        if last_position in ['WD', 'DQ']:
                            pass
                        # Only inherit CUT/MC if the player has actually played (has r1 or tot)
                        elif last_position in ['CUT', 'MC']:
                            if tot not in ["-", "--", ""] or r1 not in ["-", "--", ""]:
                                position = last_position
                        # For numeric ties, don't inherit if they have a tee time
                        elif not (':' in score or 'AM' in score.upper() or 'PM' in score.upper()):
                            position = last_position
                    else:
                        last_position = position
                        
                    player = player_tag.get_text(strip=True)
                    
                    leaderboard.append({
                        'position': position, 'player': player, 'score': score, 'today': today, 'thru': thru,
                        'r1': r1, 'r2': r2, 'r3': r3, 'r4': r4, 'tot': tot
                    })
            
        return leaderboard, tourney_info
    except requests.exceptions.HTTPError as e:
        logger.error(f"HTTP Error {e.response.status_code} fetching leaderboard: {e}")
        return [], {'name': 'Unavailable', 'course': '-', 'par': '-', 'purse': '-'}
    except requests.exceptions.RequestException as e:
        logger.error(f"Request failed fetching leaderboard: {e}")
        return [], {'name': 'Unavailable', 'course': '-', 'par': '-', 'purse': '-'}
    except Exception as e:
        logger.error(f"Failed to scrape leaderboard: {e}")
        return [], {'name': 'Unavailable', 'course': '-', 'par': '-', 'purse': '-'}

def get_owgr_rankings():
    """
    Scrapes the World Golf Rankings from ESPN.
    This ensures player names match exactly with the ESPN leaderboard.
    Returns a dictionary mapping player names (lowercase) to their integer rank.
    """
    url = "https://www.espn.com/golf/rankings"
    headers = {
        "User-Agent": ua.random,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Accept-Encoding": "gzip, deflate, br",
        "Sec-Ch-Ua": '"Not_A Brand";v="8", "Chromium";v="120", "Google Chrome";v="120"',
        "Sec-Ch-Ua-Mobile": "?0",
        "Sec-Ch-Ua-Platform": '"Windows"',
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "none",
        "Sec-Fetch-User": "?1",
        "Upgrade-Insecure-Requests": "1"
    }
    rankings = {}
    
    try:
        response = requests.get(url, headers=headers, timeout=10)
        response.raise_for_status()
        soup = BeautifulSoup(response.content, 'html.parser')
        
        # Look for player links directly, bypassing brittle table structures
        player_tags = soup.find_all('a', href=lambda h: h and '/player' in h.lower())
        
        for player_tag in player_tags:
            name = player_tag.get_text(strip=True).lower()
            if not name:
                continue
                
            # Find the containing row (could be tr or div)
            row = player_tag.find_parent(['tr', 'div'], class_=re.compile(r'Table__TR', re.I))
            if not row:
                row = player_tag.find_parent('tr')
                
            if row:
                cols = row.find_all(['td', 'div'], class_=re.compile(r'Table__TD', re.I))
                if not cols:
                    cols = row.find_all('td')
                    
                rank = None
                player_col_idx = -1
                
                # Find which column contains the player tag
                for i, col in enumerate(cols):
                    if player_tag in col.descendants or player_tag == col:
                        player_col_idx = i
                        break
                        
                # Look for a rank in columns BEFORE the player column
                if player_col_idx > 0:
                    for i in range(player_col_idx):
                        text = cols[i].get_text(strip=True)
                        match = re.search(r'\d+', text)
                        if match:
                            rank = int(match.group())
                            break
                            
                # If rank wasn't in the same row, check split tables using 'data-idx'
                if rank is None:
                    idx = row.get('data-idx')
                    if idx is not None:
                        sibling_rows = soup.find_all(['tr', 'div'], {'data-idx': idx})
                        for srow in sibling_rows:
                            if srow != row:
                                scols = srow.find_all(['td', 'div'], class_=re.compile(r'Table__TD', re.I))
                                if not scols:
                                    scols = srow.find_all('td')
                                for col in scols:
                                    text = col.get_text(strip=True)
                                    match = re.search(r'\d+', text)
                                    if match:
                                        rank = int(match.group())
                                        break
                                if rank is not None:
                                    break
                                    
                if rank is not None:
                    rankings[name] = rank
                    
        if not rankings:
            logger.warning("Could not extract any OWGR rankings. The page structure might have changed.")
    except requests.exceptions.HTTPError as e:
        logger.error(f"HTTP Error {e.response.status_code} fetching OWGR rankings: {e}")
    except requests.exceptions.RequestException as e:
        logger.error(f"Request failed fetching OWGR rankings: {e}")
    except Exception as e:
        logger.error(f"Failed to scrape ESPN Rankings: {e}")
        
    return rankings