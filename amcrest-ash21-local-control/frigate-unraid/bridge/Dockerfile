FROM python:3.12-alpine
WORKDIR /app
COPY dvrip_ptz.py onvif_bridge.py /app/
RUN mkdir -p /data
EXPOSE 8088
CMD ["python3", "-u", "/app/onvif_bridge.py"]
