from scraper import get_pga_leaderboard, get_owgr_rankings
from models import Team, Note
from extensions import db
import json

class GolfDataService:
    @staticmethod
    def get_leaderboard(tournament_id=None):
        """Service method to fetch the golf leaderboard."""
        return get_pga_leaderboard(tournament_id)
        
    @staticmethod
    def get_owgr():
        """Service method to fetch OWGR rankings."""
        return get_owgr_rankings()

class DatabaseService:
    @staticmethod
    def get_team(username, tournament_id):
        return Team.query.filter_by(username=username, tournament_id=tournament_id).first()
        
    @staticmethod
    def save_team(username, tournament_id, players_list):
        team = Team.query.filter_by(username=username, tournament_id=tournament_id).first()
        if team:
            team.players = json.dumps(players_list)
        else:
            team = Team(username=username, tournament_id=tournament_id, players=json.dumps(players_list))
            db.session.add(team)
        db.session.commit()
        
    @staticmethod
    def get_all_teams(tournament_id=None):
        query = Team.query
        if tournament_id:
            query = query.filter_by(tournament_id=tournament_id)
        return query.all()
        
    @staticmethod
    def delete_team(username, tournament_id):
        team = Team.query.filter_by(username=username, tournament_id=tournament_id).first()
        if team:
            db.session.delete(team)
            db.session.commit()

    @staticmethod
    def delete_all_teams():
        db.session.query(Team).delete()
        db.session.commit()

    @staticmethod
    def add_note(content):
        note = Note(content=content)
        db.session.add(note)
        db.session.commit()
        
    @staticmethod
    def update_note(note_id, content):
        note = db.session.get(Note, note_id)
        if note:
            note.content = content
            db.session.commit()

    @staticmethod
    def delete_note(note_id):
        note = db.session.get(Note, note_id)
        if note:
            db.session.delete(note)
            db.session.commit()

    @staticmethod
    def get_all_notes():
        return Note.query.order_by(Note.created_at.desc()).all()