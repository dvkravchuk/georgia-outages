FROM apify/actor-python:3.14
COPY --chown=myuser:myuser . ./
RUN pip install --no-cache-dir .
CMD ["sh", ".actor/start.sh"]
