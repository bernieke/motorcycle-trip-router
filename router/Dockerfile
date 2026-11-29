FROM eclipse-temurin:17-jdk AS ext

ADD --chmod=644 --checksum=sha256:8462f758d9ea49edaded557cec5c687a0a24f004ec371cd4daaeb0534824ea33 \
    https://repo1.maven.org/maven2/com/graphhopper/graphhopper-web/11.1/graphhopper-web-11.1.jar \
    /graphhopper/graphhopper-web.jar
COPY graphhopper-extension /graphhopper-extension
RUN mkdir /classes \
 && javac --release 17 -cp /graphhopper/graphhopper-web.jar -d /classes \
        /graphhopper-extension/router/*.java \
 && jar cf /graphhopper/router-ext.jar -C /classes .

FROM python:3.12-bookworm

VOLUME /code

# Install requirements
RUN --mount=type=bind,source=requirements.txt,target=/tmp/requirements.txt \
 apt-get update \
 && apt-get upgrade -y \
 && apt-get install -y \
        openjdk-17-jre-headless \
        osmium-tool \
 && apt-get autoremove -y \
 && apt-get autoclean \
 && pip3 install --no-cache-dir -r /tmp/requirements.txt

COPY --from=ext /graphhopper /opt/graphhopper

# Start server
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
CMD ["/code/router.py"]
