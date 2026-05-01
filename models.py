from extensions import db
from datetime import datetime

class Team(db.Model):
    __tablename__ = 'teams'
    username = db.Column(db.String(50), primary_key=True)
    tournament_id = db.Column(db.String(50), primary_key=True)
    players = db.Column(db.Text, nullable=False)

class Note(db.Model):
    __tablename__ = 'notes'
    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    content = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)