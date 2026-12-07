========================
FoamCAD build with Conda
========================

Container
=========

Build and run the `foamcad-conda` container with the following commands:

.. code-block:: console

    docker build --file tools/build/Docker/Dockerfile.Conda --tag foamcad-conda .
    docker run --rm --interactive --tty --volume $(pwd):/builds:z foamcad-conda

Build Code
==========

Within the `foamcad-conda` container, install the build dependencies and build
FoamCAD using the following commands:

.. code-block:: console

    conda/setup-environment.sh
    conda activate foamcad
    cmake --preset conda-linux-debug
    cmake --build build/debug
