"""
Sample artfights for previews: made up artists play a whole artfight
with the server's own scoring rules, stored exactly like the bot stores
real submissions (every collab artist gets an entry with their share,
team scores are the members' points). Previews of the standings, the
final scores and the hall of fame then show numbers that fit together
and follow the rules, before anyone has submitted.

Pure python, deterministic per server (the same sample on every
refresh).

Last docstring edit: -FoxyHunter V5.2.0
Last method edit: -FoxyHunter V5.2.0
"""
import datetime
import random

from . import scoring

ARTIST_NAMES = (
    'Luna Crystal', 'Blaze', 'Phoenix Fireclaw', 'Dark Angle', 'Katayoku no tenshi', 'Lilly FeatherHeart',
    'Moonblade Crookedclaw', 'RavenClaw', 'Lunamoon the half demon', 'Tech Demonpaw',
    'Evil Falsewing Bloodcaster', 'Astra Cosmicheart', 'FluffyPaws', 'Brick', 'Caja', 'Aster',
    'Calis', 'Adrianxs', 'Hazel Dummi', 'Karsulmon',
)
PIECE_TITLES = (
    'Some kwel power hihi >w<', 'Tragic revenge arc', 'Sworn enemies', 'But I\'m dragging my feet',
    'Belly Button Bluetooth', 'I\'m super mega gay', 'I was sitting at the table on a normal sunny day',
    'Both of them itch', 'You know who you are', 'You tangle up with toilet paper, you hold on to every crumb',
    'I work all nigh I work all day', 'Carillion', 'And I can\'t even pay electricity bills',
    'You packed your things in a carpetbag', 'Not set on my USB-stick',
)
SAMPLE_ID = 900000000000000000

class SampleRepo:
    """Just enough of ArtfightRepo for collect_hall_of_fame, over a dict."""

    def __init__(self, data: dict, end_date: datetime.date | None, prompts: dict):
        self.data = data
        self.end_date = end_date
        self.prompts = prompts

    def get_end_date(self, guild_id):
        return self.end_date

    def get_teams(self, guild_id):
        return {name: team['role'] for name, team in self.data['teams'].items()}

    def get_team_members(self, guild_id=None, team_name=None):
        return self.data['teams'][team_name]['members']

    def get_team_member(self, guild_id, team_name, user_id):
        return self.data['teams'].get(team_name, {}).get('members', {}).get(str(user_id))

    def get_prompts(self, guild_id):
        return self.prompts

def build(rules: dict, teams: list[dict], duration: int, prompts: dict, end_date: datetime.date | None,
          seed: int = 0, members_per_team: int = 4) -> dict:
    """
    Play a sample artfight.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param rules: The server's scoring rules
    :param teams: [{'name', 'role_id'}] (the server's real teams, or stand-ins)
    :param duration: Artfight days; the last one has no prompt
    :param prompts: {day: prompt} for the most popular prompt
    :param end_date: The last day, for the year
    :param seed: Keeps the sample the same between refreshes
    :param members_per_team: Artists per team
    :return: {'teams': [ranked {'name', 'role_id', 'score', 'members'}], 'repo': SampleRepo, 'names': {id: name}}
    """
    rng = random.Random(seed)
    names, rosters = {}, {}
    data = {'teams': {}}
    for index, team in enumerate(teams):
        ids = [SAMPLE_ID + index * 100 + slot for slot in range(members_per_team)]
        for slot, member_id in enumerate(ids):
            names[member_id] = ARTIST_NAMES[(index * members_per_team + slot) % len(ARTIST_NAMES)]
        rosters[team['name']] = ids
        data['teams'][team['name']] = {
            'role': team['role_id'], 'score': 0,
            'members': {str(member_id): {'points': 0, 'submissions': {}} for member_id in ids},
        }

    types = rules['types']
    tree = scoring.parse_formula(rules['formula'])
    content_days = max(1, duration - 1)
    pieces = 0

    def add_entry(team_name: str, member_id: int, url: str, points: int, title: str, day: int,
                  victims: list[int], collaborators: list[int]) -> None:
        member = data['teams'][team_name]['members'][str(member_id)]
        member['submissions'][url] = {
            'points': points, 'title': title, 'prompt_day': day,
            'victims': [str(v) for v in victims], 'collaborators': [str(c) for c in collaborators],
        }
        member['points'] += points
        data['teams'][team_name]['score'] += points

    for day in range(1, content_days + 1):
        for team_index, team in enumerate(teams):
            enemies_pool = [m for other in teams if other['name'] != team['name'] for m in rosters[other['name']]]
            if not enemies_pool:
                continue
            for artist in rosters[team['name']]:
                # stronger artists of stronger teams post a little more often
                if rng.random() > 0.62 - team_index * 0.06:
                    continue
                collab = []
                if rng.random() < 0.18:
                    collab = rng.sample([m for m in rosters[team['name']] if m != artist], k=min(rng.choice((1, 2)), members_per_team - 1))
                cap = scoring.character_cap(rules, day) or 6
                characters = rng.choice((1, 1, 1, 2, 2, 3))
                characters = max(1, min(characters, cap))
                owners = [rng.choice(enemies_pool) for _ in range(characters)]
                friendly = 1 if rng.random() < 0.15 else 0
                if friendly and characters < cap:
                    owners.append(rng.choice(rosters[team['name']]))
                enemies = sum(1 for owner in owners if owner in enemies_pool)
                friendlies = len(owners) - enemies

                roll = rng.random()
                if rules['grace_minutes'] and day > 1 and roll < 0.1:
                    kind, prompt_day = 'grace', day - 1
                elif day > 2 and roll < 0.14:
                    kind, prompt_day = 'late', day - 2
                elif roll > 0.97:
                    kind, prompt_day = 'unrelated', 0
                else:
                    kind, prompt_day = 'current', day

                piece_type = types[min(len(types) - 1, int(rng.triangular(0, len(types), len(types) * 0.75)))]
                result = scoring.score(rules, piece_type['key'], rng.random() < 0.55, rng.random() < 0.3,
                                       enemies, friendlies, kind, prompt_day, 1 + len(collab), tree)
                pieces += 1
                url = f'https://example.com/sample/{pieces}.png'
                title = PIECE_TITLES[pieces % len(PIECE_TITLES)]
                victims = sorted({owner for owner in owners if owner in enemies_pool})
                artists = [artist] + collab
                for position, member_id in enumerate(artists):
                    others = [m for m in artists if m != member_id]
                    add_entry(team['name'], member_id, url, result['shares'][position], title, prompt_day, victims, others)

    ranked = sorted(
        ({'name': team['name'], 'role_id': team['role_id'], 'score': data['teams'][team['name']]['score'],
          'members': members_per_team} for team in teams),
        key=lambda team: team['score'], reverse=True)
    return {'teams': ranked, 'repo': SampleRepo(data, end_date, prompts), 'names': names}
