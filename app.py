from flask import Flask, jsonify, render_template
from werkzeug.exceptions import RequestEntityTooLarge
import config
from routes.api import api
from services.document_store import initialize

app = Flask(__name__)
app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024
app.register_blueprint(api, url_prefix='/api')
initialize()


@app.route('/')
def index():
    return render_template('index.html', model=config.MODEL)


@app.errorhandler(RequestEntityTooLarge)
def large_file(_error):
    return jsonify(error='Размер запроса превышает 16 МБ.'), 413


if __name__ == '__main__':
    app.run()
