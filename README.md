# Openrelik worker EZTools Execution
## Description
This worker runs eric zimmerman's tools (PECmd, LECmd, AmcacheParser and AppCompatCacheParse = execution focused) against a filetree consistent archives (like KAPE image .zip files).

NOTE: PECmd is not supported on linux, temporarily replacing functionality with pyscca

This is required as some of the tools use filenames and file paths to match transaction logs, which is incompatible with how OpenRelik renames input files.

This is not the optimal solution, but it works!


Supports a `.openrelik-config` YAML file provided as part of a `openrelik-config.zip`, as well as passthrough (so the config is passed to later workflows).

Supply a `.openrelik-config` YAML file in an `openrelik-config.zip` archive to this worker and it will prefix any output with the included `hostname:` vakye.

## Deploy
Update your `config.env` file to set `OPENRELIK_WORKER_EZEXECUTION_VERSION` to the tagged release version you want to use.

Add the below configuration to the OpenRelik docker-compose.yml file, you may need to update the `image:` value to point to the container in a  registry.

```
openrelik-worker-remd:
    container_name: openrelik-worker-ezexecution
    image: openrelik-worker-ezexecution:${OPENRELIK_WORKER_EZEXECUTION_VERSION}
    restart: always
    environment:
      - REDIS_URL=redis://openrelik-redis:6379
    volumes:
      - ./data:/usr/share/openrelik/data
    command: "celery --app=src.app worker --task-events --concurrency=4 --loglevel=INFO -Q openrelik-worker-ezexecution"
    
    # ports:
      # - 5678:5678 # For debugging purposes.
```
