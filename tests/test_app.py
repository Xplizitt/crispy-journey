import pytest
import part_lister.database as db_mod
from part_lister.app import app as flask_app


@pytest.fixture
def app(tmp_path):
    db_path = tmp_path / "test_app.db"
    flask_app.config['DATABASE'] = str(db_path)
    flask_app.config['TESTING'] = True
    db_mod.DATABASE_PATH = str(db_path)
    db_mod.init_db()
    yield flask_app


@pytest.fixture
def client(app):
    return app.test_client()


def test_index_loads(client):
    """
    Tests that the index page loads with a 200 OK status code.
    """
    response = client.get('/')
    assert response.status_code == 200

