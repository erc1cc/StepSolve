# The self-hosted image reader, for AWS Lambda (arm64). Built from services/ocr:
#   docker build --platform linux/arm64 -t stepsolve-ocr services/ocr
FROM public.ecr.aws/lambda/python:3.13
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Pix2Text MFR 1.5 (MIT licence), pinned to a commit and checked against its hashes.
ARG MODEL=https://huggingface.co/breezedeus/pix2text-mfr-1.5/resolve/1cef9f0bdcd6a4c63df7de1311fb0894593340cc
ADD --chmod=644 --checksum=sha256:080a3f660f08bc9ebcacdd96e34be6b6400f8c7e62d7cd0dd8251badc37f610b ${MODEL}/encoder_model.onnx /opt/model/
ADD --chmod=644 --checksum=sha256:917deb98e91a0453c5f234f58a0f32f9fb037de8527c7eb4ed394daf9e692f2a ${MODEL}/decoder_model.onnx /opt/model/
ADD --chmod=644 --checksum=sha256:4ffbeb2143e6a38324bb6111b7a8109530d38a076a8439aa5777535f0a32758a ${MODEL}/tokenizer.json /opt/model/

COPY reader.py notation.py handler.py ${LAMBDA_TASK_ROOT}/
CMD ["handler.handle"]
