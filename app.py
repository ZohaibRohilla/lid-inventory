from flask import Flask, render_template, request, redirect
from models import db, Equipment, ReleaseForm
from rules import check_overdue_items
from datetime import datetime
import pytz

app = Flask(__name__)
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///database.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
db.init_app(app)

with app.app_context():
    db.create_all()

@app.route('/')
def main_menu():
    return render_template('main_menu.html')

@app.route('/inventory')
def view_inventory():
    items = Equipment.query.all()
    alerts = check_overdue_items(items)
    return render_template('index.html', items=items, alerts=alerts)

@app.route('/add', methods=['GET', 'POST'])
def add_item():
    if request.method == 'POST':
        name = request.form['name']
        checked_out_by = request.form['user']
        ph_time = datetime.now(pytz.timezone('Asia/Manila'))
        new_item = Equipment(name=name, checked_out_by=checked_out_by, checked_out_at=ph_time)
        db.session.add(new_item)
        db.session.commit()
        return redirect('/')
    return render_template('add_item.html')

@app.route('/return/<int:item_id>')
def return_item(item_id):
    item = Equipment.query.get_or_404(item_id)
    item.is_returned = True
    ph_time = datetime.now(pytz.timezone('Asia/Manila'))
    item.returned_at = ph_time
    db.session.commit()
    return redirect('/')

@app.route('/delete/<int:item_id>')
def delete_item(item_id):
    item = Equipment.query.get_or_404(item_id)
    db.session.delete(item)
    db.session.commit()
    return redirect('/')

@app.route('/release-form', methods=['GET', 'POST'])
def release_form():
    if request.method == 'POST':
        form = ReleaseForm(
            program=request.form['program'],
            course=request.form['course'],
            title=request.form['title'],
            section=request.form['section'],
            description=request.form['description'],
            activity_no=request.form['activity_no'],
            schedule=request.form['schedule'],
            group_count=request.form['group_count'],
            date_needed=request.form['date_needed'],
            instructor=request.form['instructor'],
            instructor_signature=request.form['instructor_signature'],
            qty=request.form['qty'],
            equipment=request.form['equipment'],
            specs=request.form['specs'],
            received_by=request.form['received_by'],
            received_date=request.form['received_date'],
            returned_to=request.form['returned_to'],
            return_date=request.form['return_date'],
            released_to=request.form['released_to'],
            release_date=request.form['release_date']
        )
        db.session.add(form)
        db.session.commit()
        return redirect('/')

    return render_template('release_form.html')

if __name__ == '__main__':
    app.run(debug=True)
