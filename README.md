# lxe-docker-compose-usecases

A collection of Docker Compose stacks of flexible building blocks, utilities and other sandbox environments. Most stacks in this repository are built from custom utilities that you can compile, configure, and deploy locally.

## Images

Some stacks are published as images on Docker Hub under [lxeu](https://hub.docker.com/u/lxeu).
A directory with a `Dockerfile` and a `version` file is such an image, named after the directory;
its `description` file is the one-line description on Docker Hub (at most 100 characters), and its
`README.md` (or this one) the page there.

```
./usecases images                 the images and their version
./usecases ci_ensure [image...]   build and publish the versions not yet published, update Docker Hub descriptions
./usecases ci_weekly [image...]   rebuild on the newest base images, publish as <version>-<year>w<week> and latest
./usecases dockerhub_readme       send the descriptions and READMEs to Docker Hub
./usecases run_tests              offline tests
```

Raising `version` publishes a new image with the next pipeline on `master`. The weekly build
(`1.1.0-26w49` is the build of ISO week 49 of 2026) ships the fixes of the base images without a
new version; it runs in a pipeline schedule on `master` (CI/CD > Schedules, Monday early morning).

| Variable | Meaning |
| --- | --- |
| `DOCKERHUB_USERNAME`, `DOCKERHUB_PASSWORD` | Docker Hub login. The password is a personal access token with read, write and delete scope. Without them nothing goes to Docker Hub. |
| `DOCKERHUB_NAMESPACE` | Docker Hub namespace of the images, `lxeu` by default. |
| `GITLAB_DOCKER_REGISTRY` | Also push to this GitLab registry, logged in with the job token. |
| `FORCE_BUILD_IMAGE` | Build even if the version is published already. |
| `NOT_LATEST` | Do not move `latest` to the built image. |

## License

This project is licensed under the MIT License - see the [LICENSE.md](LICENSE.md) file for details.