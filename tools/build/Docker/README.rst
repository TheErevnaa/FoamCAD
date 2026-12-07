==========================
FoamCAD build dependencies
==========================

Distributions
=============

The following commands are used to install the packages needed to build FoamCAD from source on the following distributions.


Arch Linux
----------

The following command is used to install the required packages used to compile FoamCAD on Arch Linux.

.. code-block:: console

    sudo sh tools/build/Docker/arch.sh


Debian
------

The following command is used to install the required packages used to compile FoamCAD on Debian.

.. code-block:: console

    sudo sh tools/build/Docker/debian.sh


Fedora
------

The following command is used to install the required packages used to compile FoamCAD on Fedora.

.. code-block:: console

    sudo sh tools/build/Docker/fedora.sh


Manjaro
-------

The following command is used to install the required packages used to compile FoamCAD on Manjaro Linux.

.. code-block:: console

    sudo sh tools/build/Docker/manjaro.sh


Ubuntu
------


The following command is used to install the required packages used to compile FoamCAD on Ubuntu Linux.

.. code-block:: console

    sudo sh tools/build/Docker/ubuntu.sh


Containers
==========

The following will create containers that have all the required dependencies
pre-installed that are needed to build FoamCAD from source.


Arch Linux
-----------

The following commands are used to create and run a Arch Linux build environment.

.. code-block:: console

    docker build --file tools/build/Docker/Dockerfile.Arch --tag foamcad-arch
    docker run --rm --interactive --tty --volume $(pwd):/builds:z foamcad-arch


Debian
------

The following commands are used to create and run a Debian build environment.

.. code-block:: console

    docker build --file tools/build/Docker/Dockerfile.Debian --tag foamcad-debian
    docker run --rm --interactive --tty --volume $(pwd):/builds:z foamcad-debian


Fedora
------

The following commands are used to create and run a Fedora build environment.

.. code-block:: console

    docker build --file tools/build/Docker/Dockerfile.Fedora --tag foamcad-fedora
    docker run --rm --interactive --tty --volume $(pwd):/builds:z foamcad-fedora


Manjaro
-------

The following commands are used to create and run a Manjaro build environment.

.. code-block:: console

    docker build --file tools/build/Docker/Dockerfile.Manjaro --tag foamcad-manjaro
    docker run --rm --interactive --tty --volume $(pwd):/builds:z foamcad-manjaro


Ubuntu
------

The following commands are used to create and run a Ubuntu build environment.


.. code-block:: console

    docker build --file tools/build/Docker/Dockerfile.Ubuntu --tag foamcad-ubuntu
    docker run --rm --interactive --tty --volume $(pwd):/builds:z foamcad-ubuntu


Build Code
==========

To build the FoamCAD code inside one of the running containers the following
commands should be used

.. code-block:: console

    mkdir foamcad-build
    cd foamcad-build
    cmake ../foamcad-source
    make -j$(nproc --ignore=2)
