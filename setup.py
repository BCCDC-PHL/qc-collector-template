from setuptools import setup, find_packages


setup(
    name='qc-collector-template',
    version='0.1.0',
    packages=find_packages(include=['qc_collector', 'qc_collector.*']),
    python_requires='>=3.12',
    entry_points={
        "console_scripts": [
            "qc-collector = qc_collector.__main__:main",
        ]
    },
    scripts=[],
    package_data={
    },
    install_requires=[
    ],
    description='Collect Genomics QC Data',
    url='https://github.com/BCCDC-PHL/qc-collector-template',
    author='',
    author_email='',
    include_package_data=True,
    keywords=[],
    zip_safe=False
)
