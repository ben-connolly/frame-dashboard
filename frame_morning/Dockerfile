ARG BUILD_FROM
FROM ${BUILD_FROM}

RUN apk add --no-cache python3 py3-pip py3-pillow tzdata \
    && python3 -m venv --system-site-packages /opt/venv \
    && /opt/venv/bin/pip install --no-cache-dir \
        samsungtvws icalendar recurring-ical-events font-roboto python-dateutil tzdata

COPY app /app
COPY run.sh /run.sh
RUN chmod a+x /run.sh
ENV PYTHONUNBUFFERED=1 FM_DATA=/data
CMD ["/run.sh"]
