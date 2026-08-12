import os

from fulfilment import create_app


app = create_app()
application = app  # gunicorn in render.yaml is configured as `app:application`


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5000"))
    app.run(host="0.0.0.0", port=port)