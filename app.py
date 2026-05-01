from flask import Flask, render_template, request, redirect, url_for, session
from functools import wraps
from flask_caching import Cache
from flask_wtf.csrf import CSRFProtect
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.middleware.proxy_fix import ProxyFix
from data_service import GolfDataService, DatabaseService
from extensions import db, migrate
import json
import os
import unicodedata
import re

app = Flask(__name__)
app.secret_key = 'super_secret_key' # Added secret key for sessions
csrf = CSRFProtect(app) # Enable global CSRF protection

# Tell Flask it is behind a proxy (like ngrok) so redirects and CSRF work correctly over HTTPS
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)

# In a real app, you would store this in your database or as an environment variable.
# For now, we pre-generate a secure hash for the password 'admin'
ADMIN_PASSWORD_HASH = generate_password_hash('admin')

# Get the absolute path to the directory this file is in
BASE_DIR = os.path.abspath(os.path.dirname(__file__))
DB_PATH = os.path.join(BASE_DIR, 'fantasy_golf.db')

# Configure SQLAlchemy and Flask-Migrate
app.config['SQLALCHEMY_DATABASE_URI'] = f'sqlite:///{DB_PATH}'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
db.init_app(app)
migrate.init_app(app, db)

import models

# Configure Caching - using simple in-memory cache for this example
app.config['CACHE_TYPE'] = 'SimpleCache'
app.config['CACHE_DEFAULT_TIMEOUT'] = 300 # Cache for 5 minutes
cache = Cache(app)

# Example recent tournament IDs from ESPN. 
# (You can look these up by navigating to past leaderboards on their site and checking the URL)
RECENT_TOURNAMENTS = [
    {'name': 'Current Event', 'id': None}
]

def admin_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not session.get('is_admin'):
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated_function

@cache.memoize(timeout=300)
def get_cached_leaderboard(tournament_id):
    """Caches the leaderboard data so multiple routes don't spam ESPN."""
    return GolfDataService.get_leaderboard(tournament_id)

@cache.memoize(timeout=3600)
def get_cached_owgr():
    """Caches the OWGR rankings for 1 hour."""
    return GolfDataService.get_owgr()
    
@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')
        if username == 'admin' and check_password_hash(ADMIN_PASSWORD_HASH, password):
            session['is_admin'] = True
            return redirect(url_for('admin_dashboard'))
        else:
            return render_template('login.html', error="Invalid credentials")
    return render_template('login.html')

@app.route('/logout')
def logout():
    session.pop('is_admin', None)
    return redirect(url_for('index'))

@app.route('/')
def index():
    tournament_id = request.args.get('tournament_id')
    leaderboard_data, tourney_info = get_cached_leaderboard(tournament_id)
    
    return render_template('index.html', leaderboard=leaderboard_data, tournaments=RECENT_TOURNAMENTS, current_id=tournament_id, tourney_info=tourney_info)

def parse_score(player, tourney_info):
    """
    Helper to convert ESPN score strings ('E', '-4', '+2') to integers,
    handling cut players, missed cuts (MC), and tee times appropriately.
    """
    score_str = str(player.get('score', '')).strip()
    score_str_upper = score_str.upper()
    pos_str = str(player.get('position', '')).strip().upper()
    
    # 1. Try to use the score column directly first!
    # Even if they are cut, if score is explicitly +5, we should use it.
    if score_str_upper not in ['CUT', 'WD', 'DQ', 'MC', '-', '']:
        if score_str_upper in ['E', 'EVEN']:
            return 0
        match = re.search(r'^([+\-]?\d+)', score_str)
        if match and ':' not in score_str and 'AM' not in score_str_upper and 'PM' not in score_str_upper:
            return int(match.group(1).replace('+', ''))

    # 2. Check if the TOT column contains the relative score (ESPN sometimes does this for cut players)
    tot_str = str(player.get('tot', '')).strip().upper()
    if tot_str not in ['-', '']:
        if tot_str in ['E', 'EVEN']:
            return 0
        if tot_str.startswith('+') or tot_str.startswith('-'):
            match = re.search(r'^([+\-]?\d+)', tot_str)
            if match:
                return int(match.group(1).replace('+', ''))

    # 3. Calculate score to par based directly on the rounds played (ideal for CUT/WD/MC or unknown)
    total_strokes = 0
    rounds_played = 0
    for r in ['r1', 'r2', 'r3', 'r4']:
        val = str(player.get(r, '-')).strip()
        if val.isdigit():
            total_strokes += int(val)
            rounds_played += 1
            
    if rounds_played > 0:
        par_str = str(tourney_info.get('par', '72'))
        par = int(par_str) if par_str.isdigit() else 72
        return total_strokes - (par * rounds_played)
        
    # 4. Fallback if rounds are empty but tot is present
    if tot_str.isdigit():
        tot_strokes = int(tot_str)
        par_str = str(tourney_info.get('par', '72'))
        par = int(par_str) if par_str.isdigit() else 72
        # Better guessing for rounds played based on total strokes
        if tot_strokes < 100:
            return tot_strokes - par
        elif tot_strokes < 180:
            return tot_strokes - (par * 2)
        elif tot_strokes < 250:
            return tot_strokes - (par * 3)
        else:
            return tot_strokes - (par * 4)
            
    # 5. Handle Tee Times, unstarted fields, or unknown completely
    return 0

def format_score(score_val, raw_score="", position=""):
    """Formats the integer score back into a string like 'E', '+2', '-4' or Tee Time."""
    # If they haven't started, preserve the tee time from ESPN
    if ':' in raw_score or 'AM' in raw_score.upper() or 'PM' in raw_score.upper():
        return raw_score
        
    # Defensively ensure score_val is an integer before comparison to prevent TypeErrors.
    # If a non-numeric string slips through, default it to 0.
    try:
        score_val = int(score_val)
    except (ValueError, TypeError):
        score_val = 0
        
    # If they are cut or withdrawn, show that status alongside their calculated score
    if position.upper() in ['CUT', 'WD', 'DQ', 'MC'] or raw_score.upper() in ['CUT', 'WD', 'DQ', 'MC']:
        status = position.upper() if position.upper() in ['CUT', 'WD', 'DQ', 'MC'] else raw_score.upper()
        if score_val == 0:
            return f"{status} (E)"
        elif score_val > 0:
            return f"{status} (+{score_val})"
        else:
            return f"{status} ({score_val})"
            
    if score_val == 0:
        return "E"
    elif score_val > 0:
        return f"+{score_val}"
    else:
        return str(score_val)

def normalize_player_name(name):
    """Normalizes player names for better matching between leaderboard and OWGR."""
    # Remove amateur tag before processing
    name = re.sub(r'\s*\(a\)$', '', name, flags=re.IGNORECASE)
    # Remove accents/diacritics
    name = unicodedata.normalize('NFKD', name).encode('ASCII', 'ignore').decode('utf-8')
    # Lowercase
    name = name.lower()
    # Remove punctuation
    name = re.sub(r'[^\w\s]', '', name)
    # Remove suffixes like jr, sr, iii
    name = re.sub(r'\s+(jr|sr|iii|ii|iv)$', '', name)
    return name.strip()

@app.route('/create_team', methods=['GET', 'POST'])
def create_team():
    tournament_id = request.args.get('tournament_id')
    edit_username = request.args.get('edit_username')
    leaderboard_data, _ = get_cached_leaderboard(tournament_id)
    owgr_data = get_cached_owgr()
    
    # Normalize OWGR keys for better matching
    normalized_owgr = {}
    for k, v in owgr_data.items():
        normalized_owgr[normalize_player_name(k)] = v

    # Enrich the leaderboard data with the OWGR rank
    for player in leaderboard_data:
        norm_name = normalize_player_name(player['player'])
        rank = normalized_owgr.get(norm_name)
        
        # Fallback to last name & first initial match if exact fails
        if not rank:
            parts = norm_name.split()
            last_name = parts[-1] if parts else norm_name
            matches = [v for k, v in normalized_owgr.items() if k.endswith(last_name) and (not parts or not k or k[0] == parts[0][0])]
            if len(matches) == 1:
                rank = matches[0]
                
        player['owgr'] = rank if rank else 9999
        
    # Sort the list primarily by OWGR rank
    leaderboard_data.sort(key=lambda x: x['owgr'])

    # Assign tiers based on field rank
    for i, player in enumerate(leaderboard_data):
        if i < 20:
            player['tier'] = 1
        elif i < 61:
            player['tier'] = 2
        else:
            player['tier'] = 3
            
    db_tourney_id = "current" # All teams are managed under a single "current" event ID
    existing_team = []
    if edit_username:
        team_row = DatabaseService.get_team(edit_username, db_tourney_id)
        if team_row:
            existing_team = json.loads(team_row.players)

    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        players = request.form.getlist('players')
        
        # Input Sanitization: Validate Username format
        if not username or not re.match(r'^[\w\s.-]+$', username) or len(username) > 50:
            error = "Invalid username. Please use only letters, numbers, spaces, dots, or hyphens (max 50 chars)."
            return render_template('create_team.html', players=leaderboard_data, error=error, current_id=tournament_id, existing_team=players, edit_username=username)
            
        # Input Sanitization: Validate Players List
        # Ensure all submitted players actually exist in the currently pulled leaderboard
        valid_player_names = {p['player'] for p in leaderboard_data}
        if not all(p in valid_player_names for p in players):
            error = "Invalid player selection detected."
            return render_template('create_team.html', players=leaderboard_data, error=error, current_id=tournament_id, existing_team=players, edit_username=username)
        
        # Validate tiers
        tier_counts = {1: 0, 2: 0, 3: 0}
        for player_name in players:
            for p in leaderboard_data:
                if p['player'] == player_name:
                    tier_counts[p['tier']] += 1
                    break
                    
        if username and len(players) == 5 and tier_counts[1] == 2 and tier_counts[2] == 2 and tier_counts[3] == 1:
            DatabaseService.save_team(username, db_tourney_id, players)
            if session.get('is_admin'):
                return redirect(url_for('admin_dashboard'))
            return redirect(url_for('fantasy_leaderboard', tournament_id=tournament_id))
        else:
            error = "Please provide a username and select exactly 2 Tier 1, 2 Tier 2, and 1 Tier 3 players."
            return render_template('create_team.html', players=leaderboard_data, error=error, current_id=tournament_id, existing_team=players, edit_username=username)
            
    return render_template('create_team.html', players=leaderboard_data, current_id=tournament_id, existing_team=existing_team, edit_username=edit_username)

@app.route('/fantasy')
def fantasy_leaderboard():
    tournament_id = request.args.get('tournament_id')
    pga_data, tourney_info = get_cached_leaderboard(tournament_id)
    
    # Create raw and normalized lookups to guarantee we find the player
    raw_pga = { p['player']: p for p in pga_data }
    normalized_pga = { normalize_player_name(p['player']): p for p in pga_data }
    
    db_tourney_id = "current" # The fantasy leaderboard is always for the "current" set of teams
    teams = DatabaseService.get_all_teams(db_tourney_id)
    
    fantasy_standings = []
    for t in teams:
        user = t.username
        team = json.loads(t.players)
        
        team_details = []
        for player_name in team:
            # 1. Try exact string match first
            p_data = raw_pga.get(player_name)
            
            # 2. Try normalized match (handles punctuation, trailing asterisks, etc.)
            if not p_data:
                p_data = normalized_pga.get(normalize_player_name(player_name))
                
            # 3. Aggressive Fallback: Last name + First initial match
            # This is crucial for when ESPN drastically alters a name mid-tournament (e.g., "Matt" to "Matthew" or "S. Scheffler")
            if not p_data:
                norm_drafted = normalize_player_name(player_name)
                parts = norm_drafted.split()
                last_name = parts[-1] if parts else norm_drafted
                for live_name, live_data in normalized_pga.items():
                    if live_name.endswith(last_name) and (not parts or not live_name or live_name[0] == parts[0][0]):
                        p_data = live_data
                        break
            
            if p_data:
                score_val = parse_score(p_data, tourney_info)
                # Use the raw score string for display, just like the main leaderboard, to ensure consistency.
                display_score = p_data.get('score', '-').strip()
                if not display_score: display_score = "-" # Ensure it's not an empty string
                thru = p_data.get('thru', '-')
                today = p_data.get('today', '-')
            else:
                # Fallback if player completely missing from leaderboard
                score_val = 0
                display_score = "-"
                thru = '-'
                today = '-'
                
            team_details.append({'name': player_name, 'score': display_score, 'score_val': score_val, 'thru': thru, 'today': today})
            
        # Sort players within the team by their score (lowest to highest)
        team_details.sort(key=lambda p: p['score_val'])

        # Sum integer scores for the team math
        team_score = sum(p['score_val'] for p in team_details)
        display_total = format_score(team_score) # Format the integer total for display
        fantasy_standings.append({'user': user, 'total_score': team_score, 'display_total': display_total, 'team': team_details})
        
    # Sort standings by total score (lowest is best in golf)
    fantasy_standings.sort(key=lambda x: x['total_score'])
    
    return render_template('fantasy.html', standings=fantasy_standings, current_id=tournament_id)

@app.route('/admin')
@admin_required
def admin_dashboard():
    teams = DatabaseService.get_all_teams()
    notes = DatabaseService.get_all_notes()
    
    parsed_teams = []
    for t in teams:
        parsed_teams.append({
            'username': t.username,
            'tournament_id': t.tournament_id,
            'players': json.loads(t.players)
        })
        
    return render_template('admin.html', teams=parsed_teams, notes=notes)

@app.route('/admin/delete_team/<username>/<tournament_id>', methods=['POST'])
@admin_required
def delete_team(username, tournament_id):
    DatabaseService.delete_team(username, tournament_id)
    return redirect(url_for('admin_dashboard'))

@app.route('/admin/delete_all_teams', methods=['POST'])
@admin_required
def delete_all_teams():
    DatabaseService.delete_all_teams()
    return redirect(url_for('admin_dashboard'))

@app.route('/admin/add_note', methods=['POST'])
@admin_required
def add_note():
    content = request.form.get('content')
    if content:
        DatabaseService.add_note(content)
    return redirect(url_for('admin_dashboard'))

@app.route('/admin/edit_note/<int:note_id>', methods=['POST'])
@admin_required
def edit_note(note_id):
    content = request.form.get('content')
    if content:
        DatabaseService.update_note(note_id, content)
    return redirect(url_for('admin_dashboard'))

@app.route('/admin/delete_note/<int:note_id>', methods=['POST'])
@admin_required
def delete_note(note_id):
    DatabaseService.delete_note(note_id)
    return redirect(url_for('admin_dashboard'))

@app.route('/notes')
def notes():
    notes_data = DatabaseService.get_all_notes()
    return render_template('notes.html', notes=notes_data)

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000, debug=True)